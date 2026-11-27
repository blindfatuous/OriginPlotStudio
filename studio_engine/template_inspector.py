"""Inspect actual projects; unsupported properties are recorded as null/errors."""
from .origin_controller import sha256


def inspect_project(c, path, *, loaded=False):
    if not loaded:
        c.load(path)
    errors=[]
    def number(expr):
        try: return c.number(expr)
        except Exception as e: errors.append({'expression':expr,'error':str(e)}); return None
    def string(expr):
        try: return c.string(expr)
        except Exception as e: errors.append({'expression':expr,'error':str(e)}); return None
    result={'file':str(path),'sha256':sha256(path),'version':c.version,'backend':c.backend,'workbooks':[],'graphs':[]}
    if c.op:
        books=c.op.pages('w')
    else: books=c.app.WorksheetPages
    for b in books:
        book={'name': b.name if c.op else b.Name,'long_name':b.lname if c.op else b.LongName,'sheets':[]}
        for wi,w in enumerate(b if c.op else b.Layers):
            c.execute(f'win -a {book["name"]}; page.active={wi+1};')
            sheet={'name':string('wks.name$'),'rows':number('wks.nrows'),'columns':[]}
            for ci in range(int(number('wks.ncols') or 0)):
                sheet['columns'].append({k:(string(f'wks.col{ci+1}.{v}$') if k in ['name','long_name','units'] else number(f'wks.col{ci+1}.{v}'))
                    for k,v in [('name','name'),('long_name','lname'),('units','unit'),('designation','type')]})
            book['sheets'].append(sheet)
        result['workbooks'].append(book)
    for gn in c.graphs():
        c.activate(gn)
        g={'name':gn,'size':{k:number('page.'+k) for k in ['width','height','units']},'layers':[]}
        count=int(number('page.nlayers') or 1)
        for li in range(1,count+1):
            c.activate(gn,li)
            layer={'index':li,'name':string('layer.name$'),'layout':{k:number('layer.'+k) for k in ['left','top','width','height']},'axes':{},'labels':{},'plots':[],'graphic_objects':[]}
            for axis in ['x','y','x2','y2']:
                layer['axes'][axis]={k:number(f'layer.{axis}.{k}') for k in ['from','to','inc','type','show','minorTicks','thick']}
                layer['axes'][axis]['tick_font']=number(f'layer.{axis}.label.font')
                layer['axes'][axis]['tick_font_size']=number(f'layer.{axis}.label.pt')
            for label in ['XB','YL','XT','YR','legend']:
                layer['labels'][label]={'text':string(label+'.text$'),'font':number(label+'.font'),'font_size':number(label+'.fsize'),
                                         'x':number(label+'.x'),'y':number(label+'.y')}
            c.execute('apObjects$="";doc -e G {apObjects$=apObjects$+"|%B";};')
            for name in dict.fromkeys(string('apObjects$').split('|')):
                if name and name.replace('_','').isalnum():
                    layer['graphic_objects'].append({'name':name,'text':string(name+'.text$'),'show':number(name+'.show'),
                         'font':number(name+'.font'),'font_size':number(name+'.fsize'),'x':number(name+'.x'),'y':number(name+'.y'),'rotation':number(name+'.rotate')})
            c.execute('layer -c;')
            for pi in range(1,int(number('count') or 0)+1):
                p={'index':pi,'range':f'[{gn}]{li}!{pi}'}
                if c.op:
                    p['source_y']=c.op.find_graph(gn)[li-1].plot_list()[pi-1].name
                else:
                    p['source_y']=list(list(list(c.app.GraphPages)[c.graphs().index(gn)].Layers)[li-1].DataPlots)[pi-1].Name
                c.execute(f'range apR={p["range"]};')
                for key,flag in [('line_color','c'),('line_width','w'),('line_style','d'),('line_connection','l'),('symbol_kind','k'),('symbol_size','z'),('plot_type','pt')]:
                    try:
                        c.execute(f'apVal=0/0; get apR -{flag} apVal;')
                        p[key]=number('apVal')
                    except Exception as e: p[key]=None; errors.append({'expression':key,'error':str(e)})
                try:
                    c.execute(f'%A=xof({p["source_y"]}); apX$=%A;')
                    p['source_x']=string('apX$')
                    c.execute(f'apXT$=%({pi}X,@LG); apYT$=%({pi}Y,@LG);')
                    p['x_long_name_and_units']=string('apXT$');p['y_long_name_and_units']=string('apYT$')
                except Exception as e: p['source_x']=None; errors.append({'expression':'source_x','error':str(e)})
                layer['plots'].append(p)
            g['layers'].append(layer)
        result['graphs'].append(g)
    result['inspection_errors']=errors
    result['note']='No worksheet pages means the project may contain loose datasets; source names are reported as Origin returned them.'
    assert result['sha256']==sha256(path), '原模板发生改变'
    return result
