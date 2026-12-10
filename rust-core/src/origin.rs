//! Origin's local COM server. Interface pointers stay in their owning STA.
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    cell::RefCell,
    collections::HashMap,
    mem::ManuallyDrop,
    ptr,
    sync::atomic::{AtomicU64, Ordering},
};
use windows::Win32::{
    Foundation::{VARIANT_BOOL, VARIANT_FALSE, VARIANT_TRUE},
    System::{
        Com::{
            CLSCTX_LOCAL_SERVER, CLSIDFromProgID, COINIT_APARTMENTTHREADED, CoCreateInstance,
            CoInitializeEx, CoUninitialize, DISPATCH_FLAGS, DISPATCH_METHOD, DISPATCH_PROPERTYGET,
            DISPATCH_PROPERTYPUT, DISPPARAMS, EXCEPINFO, IDispatch, SAFEARRAY,
        },
        Ole::{
            DISPID_NEWENUM, DISPID_PROPERTYPUT, IEnumVARIANT, SafeArrayCreateVector,
            SafeArrayGetDim, SafeArrayGetElement, SafeArrayGetLBound, SafeArrayGetUBound,
            SafeArrayPutElement,
        },
        Variant::{
            VARENUM, VARIANT, VARIANT_0_0_0, VT_ARRAY, VT_BOOL, VT_BSTR, VT_DISPATCH, VT_EMPTY,
            VT_I2, VT_I4, VT_I8, VT_NULL, VT_R4, VT_R8, VT_UI1, VT_UI2, VT_UI4, VT_UI8, VT_UNKNOWN,
            VT_VARIANT, VariantClear,
        },
    },
};
use windows::core::{BSTR, ComInterface, Error, GUID, IUnknown, PCWSTR, w};

const LOCALE_USER_DEFAULT: u32 = 0x0400;
type Result<T> = std::result::Result<T, String>;

fn failure(action: &str, err: Error) -> String {
    format!(
        "Origin {action} 失败（0x{:08X}）：{}",
        err.code().0 as u32,
        err.message()
    )
}

#[repr(transparent)]
#[derive(Default)]
struct Variant(VARIANT);

impl Drop for Variant {
    fn drop(&mut self) {
        // This wrapper owns the allocations referred to by the VARIANT.
        unsafe {
            let _ = VariantClear(&mut self.0);
        }
    }
}

impl Variant {
    fn new(tag: VARENUM, value: VARIANT_0_0_0) -> Self {
        let mut variant = Self::default();
        unsafe {
            let raw = &mut *variant.0.Anonymous.Anonymous;
            raw.vt = tag;
            raw.Anonymous = value;
        }
        variant
    }

    fn number(value: f64) -> Self {
        Self::new(VT_R8, VARIANT_0_0_0 { dblVal: value })
    }

    fn from_json(value: Value) -> Result<Self> {
        Ok(match value {
            Value::Null => Self::default(),
            Value::Bool(value) => Self::new(
                VT_BOOL,
                VARIANT_0_0_0 {
                    boolVal: if value { VARIANT_TRUE } else { VARIANT_FALSE },
                },
            ),
            Value::Number(value) => match value.as_i64().and_then(|v| i32::try_from(v).ok()) {
                Some(value) => Self::new(VT_I4, VARIANT_0_0_0 { lVal: value }),
                None => Self::number(value.as_f64().ok_or("Origin 参数超出数值范围。")?),
            },
            Value::String(value) => Self::new(
                VT_BSTR,
                VARIANT_0_0_0 {
                    bstrVal: ManuallyDrop::new(BSTR::from(value)),
                },
            ),
            Value::Array(values) => Self::array(values)?,
            Value::Object(_) => return Err("Origin 参数不支持对象。".into()),
        })
    }

    fn array(values: Vec<Value>) -> Result<Self> {
        let len = i32::try_from(values.len()).map_err(|_| "Origin 工作表超出可传输长度。")?;
        // Origin's Automation interface accepts a vector of numeric variants.
        let array = unsafe { SafeArrayCreateVector(VT_VARIANT, 0, len as u32) };
        if array.is_null() {
            return Err("无法为 Origin 工作表分配内存。".into());
        }
        let owner = Self::new(
            VARENUM(VT_ARRAY.0 | VT_VARIANT.0),
            VARIANT_0_0_0 { parray: array },
        );
        for (index, value) in (0..len).zip(values) {
            let item = Self::number(value.as_f64().ok_or("Origin 工作表需要数值列。")?);
            // SafeArrayPutElement copies the variant, so owner and item can drop independently.
            unsafe { SafeArrayPutElement(array, &index, ptr::from_ref(&item.0).cast()) }
                .map_err(|err| failure("写入工作表数组", err))?;
        }
        Ok(owner)
    }

    fn object(&self) -> Result<IUnknown> {
        // Clone the reference before the owning VARIANT is cleared.
        let raw = unsafe { &*self.0.Anonymous.Anonymous };
        match raw.vt {
            VT_UNKNOWN => {
                unsafe { (&*raw.Anonymous.punkVal).clone() }.ok_or("Origin 返回了空接口。".into())
            }
            VT_DISPATCH => unsafe { (&*raw.Anonymous.pdispVal).clone() }
                .ok_or("Origin 返回了空接口。")?
                .cast()
                .map_err(|err| failure("转换 COM 接口", err)),
            _ => Err("Origin 未返回 COM 对象。".into()),
        }
    }

    fn to_json(&self, session: &mut Session) -> Result<Value> {
        let raw = unsafe { &*self.0.Anonymous.Anonymous };
        let value = &raw.Anonymous;
        // Inspect the tag before reading the corresponding union member.
        Ok(unsafe {
            match raw.vt {
                VT_EMPTY | VT_NULL => Value::Null,
                VT_BOOL => json!(value.boolVal != VARIANT_BOOL(0)),
                VT_I2 => json!(value.iVal),
                VT_I4 => json!(value.lVal),
                VT_I8 => json!(value.llVal),
                VT_UI1 => json!(value.bVal),
                VT_UI2 => json!(value.uiVal),
                VT_UI4 => json!(value.ulVal),
                VT_UI8 => json!(value.ullVal),
                VT_R4 => json!(value.fltVal),
                VT_R8 => json!(value.dblVal),
                VT_BSTR => json!(value.bstrVal.to_string()),
                VT_DISPATCH | VT_UNKNOWN => {
                    let dispatch = self
                        .object()?
                        .cast()
                        .map_err(|err| failure("取对象", err))?;
                    json!({ "object": session.register(dispatch) })
                }
                tag if tag.0 & VT_ARRAY.0 != 0 => {
                    Array::new(value.parray, VARENUM(tag.0 & !VT_ARRAY.0))?
                        .read(session, &mut [])?
                }
                tag => return Err(format!("Origin 返回了不支持的变量类型 {}。", tag.0)),
            }
        })
    }
}

struct Array {
    contents: *const SAFEARRAY,
    axes: Vec<std::ops::RangeInclusive<i32>>,
    tag: VARENUM,
}

impl Array {
    // The returned reader borrows the array only while converting its owning variant.
    unsafe fn new(contents: *const SAFEARRAY, tag: VARENUM) -> Result<Self> {
        if contents.is_null() {
            return Err("Origin 返回了空数组。".into());
        }
        let dimensions = unsafe { SafeArrayGetDim(contents) };
        let axes = (1..=dimensions)
            .map(|axis| unsafe {
                let low = SafeArrayGetLBound(contents, axis)
                    .map_err(|err| failure("读取数组下界", err))?;
                let high = SafeArrayGetUBound(contents, axis)
                    .map_err(|err| failure("读取数组上界", err))?;
                Ok(low..=high)
            })
            .collect::<Result<_>>()?;
        Ok(Self {
            contents,
            axes,
            tag,
        })
    }

    fn read(&self, session: &mut Session, indices: &mut [i32]) -> Result<Value> {
        let Some(axis) = self.axes.get(indices.len()) else {
            let mut element = Variant::default();
            let mut number = 0.0_f64;
            let location = match self.tag {
                VT_VARIANT => ptr::from_mut(&mut element.0).cast(),
                VT_R8 => ptr::from_mut(&mut number).cast(),
                tag => return Err(format!("Origin 返回了不支持的数组类型 {}。", tag.0)),
            };
            unsafe { SafeArrayGetElement(self.contents, indices.as_ptr(), location) }
                .map_err(|err| failure("读取数组单元", err))?;
            return if self.tag == VT_R8 {
                Ok(json!(number))
            } else {
                element.to_json(session)
            };
        };
        let mut next = indices.to_vec();
        next.push(0);
        Ok(Value::Array(
            axis.clone()
                .map(|index| {
                    next[indices.len()] = index;
                    self.read(session, &mut next)
                })
                .collect::<Result<_>>()?,
        ))
    }
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Access {
    Get,
    Call,
    Put,
}

impl Access {
    fn flags(self) -> DISPATCH_FLAGS {
        match self {
            Self::Get => DISPATCH_PROPERTYGET,
            Self::Call => DISPATCH_FLAGS(DISPATCH_METHOD.0 | DISPATCH_PROPERTYGET.0),
            Self::Put => DISPATCH_PROPERTYPUT,
        }
    }
}

fn invoke(
    object: &IDispatch,
    id: i32,
    access: Access,
    arguments: Vec<Value>,
    name: &str,
) -> Result<Variant> {
    let mut args = arguments
        .into_iter()
        .rev()
        .map(Variant::from_json)
        .collect::<Result<Vec<_>>>()?;
    let mut put_id = DISPID_PROPERTYPUT;
    let put = matches!(access, Access::Put);
    let params = DISPPARAMS {
        rgvarg: args.as_mut_ptr().cast(),
        rgdispidNamedArgs: if put { &mut put_id } else { ptr::null_mut() },
        cArgs: args.len() as u32,
        cNamedArgs: u32::from(put),
    };
    let mut result = Variant::default();
    let mut info = EXCEPINFO::default();
    // The linked Automation functions write only into these local out parameters.
    let outcome = unsafe {
        object.Invoke(
            id,
            &GUID::zeroed(),
            LOCALE_USER_DEFAULT,
            access.flags(),
            &params,
            (!put).then_some(&mut result.0),
            Some(&mut info),
            None,
        )
    };
    let description = unsafe { ManuallyDrop::take(&mut info.bstrDescription) };
    drop(unsafe { ManuallyDrop::take(&mut info.bstrSource) });
    drop(unsafe { ManuallyDrop::take(&mut info.bstrHelpFile) });
    outcome.map_err(|error| {
        if description.is_empty() {
            failure(name, error)
        } else {
            format!("{} {}", failure(name, error), description)
        }
    })?;
    Ok(result)
}

struct Session {
    objects: HashMap<u64, IDispatch>,
}

static NEXT_OBJECT: AtomicU64 = AtomicU64::new(1);

impl Session {
    fn start() -> Result<Self> {
        unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) }
            .map_err(|err| failure("初始化 COM", err))?;
        let mut session = Self {
            objects: HashMap::new(),
        };
        let application = unsafe {
            let clsid = CLSIDFromProgID(w!("Origin.Application"))
                .map_err(|err| failure("查找 COM 注册", err))?;
            CoCreateInstance(&clsid, None, CLSCTX_LOCAL_SERVER)
                .map_err(|err| failure("启动自动化实例", err))?
        };
        session.objects.insert(0, application);
        Ok(session)
    }

    fn register(&mut self, object: IDispatch) -> u64 {
        let id = NEXT_OBJECT.fetch_add(1, Ordering::Relaxed);
        self.objects.insert(id, object);
        id
    }

    fn object(&self, id: u64) -> Result<IDispatch> {
        self.objects
            .get(&id)
            .cloned()
            .ok_or("Origin 对象已释放。".into())
    }

    fn call(&mut self, id: u64, name: &str, access: Access, args: Vec<Value>) -> Result<Value> {
        let object = self.object(id)?;
        let wide: Vec<u16> = name.encode_utf16().chain([0]).collect();
        let mut member = 0;
        unsafe {
            object.GetIDsOfNames(
                &GUID::zeroed(),
                &PCWSTR(wide.as_ptr()),
                1,
                LOCALE_USER_DEFAULT,
                &mut member,
            )
        }
        .map_err(|err| failure(name, err))?;
        invoke(&object, member, access, args, name)?.to_json(self)
    }

    fn list(&mut self, id: u64) -> Result<Value> {
        let object = self.object(id)?;
        let list = invoke(&object, DISPID_NEWENUM, Access::Get, vec![], "枚举")?;
        let enumerator: IEnumVARIANT = list
            .object()?
            .cast()
            .map_err(|err| failure("枚举接口", err))?;
        let mut entries = Vec::new();
        loop {
            let mut item = Variant::default();
            let mut fetched = 0;
            unsafe { enumerator.Next(std::slice::from_mut(&mut item.0), &mut fetched) }
                .ok()
                .map_err(|err| failure("枚举对象", err))?;
            if fetched == 0 {
                break;
            }
            entries.push(item.to_json(self)?);
        }
        Ok(Value::Array(entries))
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        self.objects.clear();
        // Session was created and is dropped on the same OS thread.
        unsafe { CoUninitialize() };
    }
}

thread_local! { static SESSION: RefCell<Option<Session>> = const { RefCell::new(None) }; }

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
pub enum Command {
    Start,
    Close,
    Invoke {
        object: u64,
        name: String,
        access: Access,
        args: Vec<Value>,
    },
    Enumerate {
        object: u64,
    },
    Release {
        object: u64,
    },
}

pub fn run(command: Command) -> Result<Value> {
    SESSION.with(|state| {
        let mut state = state.borrow_mut();
        match command {
            Command::Start => {
                if state.is_some() {
                    return Err("当前任务已有 Origin 会话。".into());
                }
                *state = Some(Session::start()?);
                Ok(json!({ "object": 0 }))
            }
            Command::Close => {
                state.take();
                Ok(Value::Null)
            }
            command => {
                let session = state.as_mut().ok_or("Origin 会话已结束。")?;
                match command {
                    Command::Invoke {
                        object,
                        name,
                        access,
                        args,
                    } => session.call(object, &name, access, args),
                    Command::Enumerate { object } => session.list(object),
                    Command::Release { object } => {
                        if object != 0 {
                            session.objects.remove(&object);
                        }
                        Ok(Value::Null)
                    }
                    Command::Start | Command::Close => unreachable!(),
                }
            }
        }
    })
}
