"""Origin automation. Dedicated instances protect the user's active session."""
from . import bootstrap
from . import rust_core
from pathlib import Path
import shutil, hashlib, json, logging, math, re
from time import monotonic, sleep

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def ltquote(value):
    value = str(value)
    if any(c in value for c in ['"', '\r', '\n']):
        raise ValueError('LabTalk 字符串不支持双引号或换行，请修改文件/样品名。')
    return '"' + value + '"'

class OriginController:
    def __init__(self, visible=False):
        self.app = self.op = None
        self.closed = False
        self._python_com = False
        try:
            started = monotonic()
            use_rust = rust_core.enabled()
            if use_rust:
                connect = rust_core.OriginDispatch.start
            else:
                import win32com.client

                self._initialize_python_com()

                def connect():
                    return win32com.client.DispatchEx('Origin.Application')

            try:
                self.app = connect()
            except Exception as exc:
                closing_server = getattr(exc, 'hresult', None) == -2146959355 or '0x80080005' in str(exc)
                if not closing_server or monotonic() - started > 10:
                    raise
                # A just-closed Origin server can still be releasing registration.
                sleep(0.8)
                self.app = connect()
            if not use_rust:
                self.app._FlagAsMethod('Execute','Load','Save','Exit','NewProject','PutWorksheet','GetWorksheet','FindWorksheet')
            self.app.Visible = int(visible)
            self.version = float(self.app.LTVar('@V'))
            self.backend = 'Rust COM/LabTalk' if use_rust else 'COM/LabTalk (Origin 2017 compatibility)'
            if self.version >= 9.8:
                self.app.Exit()
                if use_rust:
                    self.app.close()
                self.app = None
                if use_rust:
                    self._initialize_python_com()
                import originpro as op
                self.op = op
                op.set_show(visible)
                self.backend = 'originpro'
            else:
                # X-Functions can be called after Origin C startup compiles.
                self.execute('sec -poc 3;')
        except Exception as exc:
            try:
                self.close()
            except Exception:
                logging.warning('Origin cleanup failed after startup error', exc_info=True)
            from .origin_installation import discover_origin
            raise RuntimeError('无法连接本机 Origin。' + discover_origin().status
                               + '\n请在「设置 → Origin 安装」检查后重试。\n' + str(exc)) from exc

    def _initialize_python_com(self):
        import pythoncom

        pythoncom.CoInitialize()
        self._python_com = True

    def execute(self, code):
        logging.info('LabTalk: %s', code)
        if self.op:
            self.op.lt_exec(code)
        elif not self.app.Execute(code):
            raise RuntimeError('Origin LabTalk 执行失败: ' + code)

    def number(self, expression):
        if self.op:
            value=self.op.lt_float(expression)
        else:
            # LTVar reads named variables and some object properties, but does
            # NOT evaluate indexed dataset expressions on Origin 2017.
            self.execute('apReadValue='+expression+';')
            value=self.app.LTVar('apReadValue')
        return float(value) if math.isfinite(float(value)) and float(value) != -1.23456789e-300 else None

    def string(self, expression):
        return str(self.op.lt_str(expression) if self.op else self.app.LTStr(expression))

    def set_string(self,name,value):
        if self.op:self.op.set_lt_str(name,str(value))
        elif isinstance(self.app, rust_core.OriginDispatch):
            self.app.set_indexed('LTStr', name, str(value))
        else:
            import pythoncom
            dispid=self.app._oleobj_.GetIDsOfNames('LTStr')
            self.app._oleobj_.Invoke(dispid,0,pythoncom.DISPATCH_PROPERTYPUT,0,name,str(value))

    def load(self, path):
        path = Path(path).resolve()
        if self.op:
            if not self.op.open(str(path)): raise RuntimeError('无法打开工程: ' + str(path))
        else:
            self.app.IsModified = False  # Only our dedicated instance.
            if not self.app.Load(str(path)): raise RuntimeError('无法打开工程: ' + str(path))

    def load_copy(self, template, folder):
        template, folder = Path(template), Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        copied = folder / ('template_work' + template.suffix)
        shutil.copy2(template, copied)
        self.load(copied)
        return copied

    def save(self, path):
        path = Path(path).resolve()
        if self.op: self.op.save(str(path))
        elif not self.app.Save(str(path)): raise RuntimeError('Origin 保存失败: ' + str(path))
        if not path.exists() or path.stat().st_size == 0: raise RuntimeError('Origin 未生成工程文件')

    def activate(self, graph, layer=1):
        if not graph.replace('_','').isalnum(): raise ValueError('非法 Origin 短名称')
        self.execute(f'win -a {graph}; page.active={int(layer)};')

    def clear_sample_labels(self):
        """Remove old automatic sample captions on the active template-copy layer."""
        self.execute('apSampleNames$="";doc -e G {apSampleNames$=apSampleNames$+"|%B";};')
        for name in set(self.string('apSampleNames$').split('|')):
            if re.fullmatch(r'APSample[1-9][0-9]*', name, re.I):
                self.execute(f'label -r {name};')

    def write_sheet(self, name, columns, labels=None, units=None, comments=()):
        if self.op:
            w = self.op.new_sheet('w', lname=name)
            for i, col in enumerate(columns):
                w.from_list(i, list(col), lname=labels[i] if labels else '', units=units[i] if units else '',
                            comments=comments[i] if i < len(comments) else '')
            return w.get_book().name
        self.execute(f'newbook name:={name} sheet:=1 chkname:=0;')
        actual = self.string('page.name$')
        self.execute(f'wks.ncols={len(columns)};')
        # win32com's 2D SAFEARRAY is row-major. Transfer one column per call
        # to avoid the OriginExt API's different nested-array convention.
        for ci,col in enumerate(columns):
            if not self.app.PutWorksheet(actual, tuple(float(x) for x in col), 0, ci):
                raise RuntimeError('工作表数据写入失败')
        for i in range(len(columns)):
            self.execute(f'wks.col{i+1}.type={4 if i % 2 == 0 else 1};')
            if labels: self.set_string(f'wks.col{i+1}.lname$',labels[i])
            if units: self.set_string(f'wks.col{i+1}.unit$',units[i])
            if i < len(comments): self.set_string(f'wks.col{i+1}.comment$', comments[i])
        return actual

    def graphs(self):
        if self.op: return [g.name for g in self.op.pages('g')]
        return [p.Name for p in self.app.GraphPages]

    def read_column(self, book, column, count):
        """Read actual worksheet cells even if a graph shows only part of this column."""
        if self.op:
            return self.op.find_sheet('w', book).to_list(column)
        return self.app.GetWorksheet(book, 0, column, count - 1, column)

    def release_project(self):
        """Release the saved file lock so the user can edit it in another Origin."""
        if self.op:self.op.new()
        else:
            self.app.IsModified=False
            self.app.NewProject()

    def close(self):
        if self.closed:
            return

        try:
            if self.op:
                self.op.exit()
            elif self.app:
                try:
                    self.app.IsModified = False
                    self.app.Exit()
                finally:
                    if isinstance(self.app, rust_core.OriginDispatch):
                        self.app.close()
        finally:
            self.app = self.op = None
            self.closed = True
            if self._python_com:
                import pythoncom

                pythoncom.CoUninitialize()

    def __enter__(self): return self
    def __exit__(self, exc_type, exc, trace):
        if exc_type is not None:
            try:
                self.release_project()
            except Exception:
                logging.warning('Origin could not release the working project', exc_info=True)
        try:
            self.close()
        except Exception:
            if exc_type is None:
                raise
            logging.warning('Origin could not exit after a plotting error', exc_info=True)

def detect_environment():
    import sys, importlib.util, winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'Origin.Application\CLSID') as key:
            clsid = winreg.QueryValue(key, None)
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, 'CLSID\\'+clsid+r'\LocalServer32') as key:
            server = winreg.QueryValue(key, None)
    except OSError: server = None
    return {'python':sys.executable,'origin_server':server,'installed':bool(server),
            'packages':{m:bool(importlib.util.find_spec(m)) for m in ['originpro','win32com','pandas','numpy','openpyxl','tkinter','tkinterdnd2']}}
