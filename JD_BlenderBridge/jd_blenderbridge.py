"""JD Blender Bridge. Local per-user file transport. No network dependencies."""
bl_info = {"name":"JD BlenderBridge","blender":(5, 3, 0),"version":(1, 2, 3),"category":"System"}
import os, sys, time, json, secrets, hashlib, hmac, io, contextlib, traceback, argparse
from pathlib import Path

BASE = Path(os.environ["LOCALAPPDATA"]) / "JD_BlenderBridge"
PID = os.getpid()
ROOT = BASE / str(PID)
KEY = None
SEQ = 0
_STATUS_WARNED = set()

def put(path, data, *, best_effort=False):
    """Publish complete JSON atomically; Windows readers may briefly block replace."""
    tmp = path.with_suffix(".tmp-" + secrets.token_hex(8))
    try:
        tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        for attempt in range(8):
            try:
                os.replace(tmp,path)
                return True
            except PermissionError as error:
                if getattr(error,'winerror',None) not in (5,32,33) or attempt == 7:
                    raise
                time.sleep(min(.01 * 2**attempt,.25))
    except PermissionError as error:
        if not best_effort or getattr(error,'winerror',None) not in (5,32,33):
            raise
        if path not in _STATUS_WARNED:
            print(f'JD WARNING: progress update temporarily unavailable: {path}: {error}',
                  file=sys.stderr,flush=True)
            _STATUS_WARNED.add(path)
        return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass

def sign(key, data):
    return hmac.new(key,json.dumps(data,sort_keys=True).encode(),hashlib.sha256).hexdigest()

def state():
    c=bpy.context
    return dict(pid=PID,blend=bpy.data.filepath,scene=c.scene.name,dirty=bpy.data.is_dirty,
        frame=c.scene.frame_current,mode=c.mode,active=getattr(getattr(c,"active_object",None),"name",None),
        selected=[o.name for o in getattr(c,"selected_objects",[])][:50],objects=len(c.scene.objects),
        background=bpy.app.background,version=bpy.app.version_string,undo=SEQ)

def handle(q):
    global SEQ
    op=q["op"]
    before=state()
    if op=="inspect":return before
    if not before["blend"] or Path(q["blend"])!=Path(before["blend"]) or q["scene"]!=before["scene"]:
        raise ValueError("Target changed. Inspect again.")
    if op=="capture":
        w=next(w for w in bpy.context.window_manager.windows if w.scene==bpy.context.scene)
        a=next(a for a in w.screen.areas if a.type=="VIEW_3D")
        with bpy.context.temp_override(window=w,area=a,region=next(r for r in a.regions if r.type=="WINDOW")):
            out=ROOT/(q["id"]+".png")
            if "FINISHED" not in bpy.ops.screen.screenshot_area(filepath=str(out)):raise RuntimeError("No capture")
        return str(out)
    if op!="run":raise ValueError("Unknown action")
    f=Path(q["file"]).resolve(strict=True)
    if f.parent!=(ROOT/"scripts").resolve() or f.suffix!=".py":raise ValueError("Outside script directory")
    src=f.read_bytes()
    if hashlib.sha256(src).hexdigest()!=q["sha256"]:raise ValueError("Script changed")
    code=compile(src,str(f),"exec")
    ns={"__name__":"__main__","__file__":str(f),"bpy":bpy}
    log=io.StringIO()
    if q["edit"]:
        if before["mode"]!="OBJECT":raise ValueError("Object Mode required")
        bpy.ops.ed.undo_push(message="Before JD edit")
    try:
        with contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):exec(code,ns)
    finally:
        if q["edit"]:
            bpy.context.view_layer.update()
            bpy.ops.ed.undo_push(message="JD "+f.stem[:40])
            SEQ+=1
            for w in bpy.context.window_manager.windows:
                for a in w.screen.areas:a.tag_redraw()
    return dict(before=before,after=state(),output=log.getvalue()[-16000:],result=ns.get("result"))

seen=set()
def tick():
    try:
        if bpy.context.scene is None:return .5
        for path in ROOT.glob("*.request"):
            ident=path.stem
            if len(ident)!=32 or not all(x in "0123456789abcdef" for x in ident):continue
            try:
                q=json.loads(path.read_text(encoding="utf8"))
                if not hmac.compare_digest(q.pop("mac"),sign(KEY,q)):raise ValueError("Invalid signature")
                if q["pid"]!=PID or q["id"]!=ident or ident in seen or abs(time.time()-q["time"])>15:
                    raise ValueError("Expired, replayed or misdirected request")
                seen.add(ident)
                ans={"ok":True,"data":handle(q)}
                json.dumps(ans)
            except BaseException:
                ans={"ok":False,"error":traceback.format_exc()[-3000:]}
            path.unlink(missing_ok=True)
            put(ROOT/(ident+".reply"),ans)
            break
    except Exception:traceback.print_exc()
    return .2

def start():
    global KEY
    if bpy.app.background or bpy.app.timers.is_registered(tick):return
    (ROOT/"scripts").mkdir(parents=True,exist_ok=True)
    KEY=secrets.token_bytes(32)
    put(ROOT/"session.json",{"key":KEY.hex()})
    bpy.app.timers.register(tick,persistent=True)

def stop():
    global KEY
    if bpy.app.timers.is_registered(tick):bpy.app.timers.unregister(tick)
    (ROOT/"session.json").unlink(missing_ok=True)
    KEY=None

if __name__!="__main__":
    import bpy
    JD_WORKER = 'JD_FBM=\'shader JD_FBM3(\\n vector Coordinates=vector(0), vector Stretch=vector(1), vector Offset=vector(0),\\n float Scale=1, float Detail=2, float Roughness=0.5, float Lacunarity=2,\\n output float Factor=0)\\n{\\n point q=point((Coordinates*Stretch+Offset)*Scale);\\n float a=1, accum=0, weights=0;\\n float count=clamp(Detail,0.0,15.0);\\n int oct=(int)floor(count);\\n for(int i=0;i<=oct;i++){\\n   accum+=a*snoise(q);\\n   weights+=a;\\n   q*=Lacunarity;\\n   a*=Roughness;\\n }\\n float f=count-oct;\\n float signal=accum/weights;\\n if(f>0) signal=mix(signal,(accum+a*snoise(q))/(weights+a),f);\\n Factor=clamp(0.5+0.5*signal,0.0,1.0);\\n}\\n\\n\'\ndef procedural(m,surface,rs):\n    import re,math\n    g=m[\'graph\']\n    owner=surface.parent()\n    memo={}\n    def scalar(x):\n        return sum(a*b for a,b in zip(x,(.2126,.7152,.0722))) if isinstance(x,list) else x\n    def make(mx,red,label,color=False):\n        t=\'redshift::\'+red if rs else \'mtlx\'+mx\n        n=owner.createNode(t,\'JD_\'+re.sub(\'[^A-Za-z0-9_]\',\'_\',label)[:55])\n        if color and not rs:n.parm(\'signature\').set(\'color3\')\n        return n\n    def setval(n,k,x):\n        p=n.parmTuple(k)\n        if not p:raise ValueError(n.name()+\' missing \'+k)\n        v=list(x) if isinstance(x,(list,tuple)) else [x]*len(p)\n        p.set(tuple((v+[1]*4)[:len(p)]))\n    def wire(n,k,x,color=False):\n        if isinstance(k,int):k=n.inputNames()[k]\n        if isinstance(x,str):x=emit(x,color)\n        if isinstance(x,hou.Node):n.setInput(n.inputNames().index(k),x,0)\n        else:setval(n,k,x if color else scalar(x))\n    def mix(a,b,t,c,label):\n        n=make(\'mix\',\'RSColorMix\' if c else \'RSMathMix\',label,c)\n        wire(n,0 if rs else 1,a,c);wire(n,1 if rs else 0,b,c);wire(n,2,t)\n        return n\n    def remap(args,clamp,label):\n        n=make(\'range\',\'RSMathRange\',label)\n        for i,x in zip([0,1,2,3,4] if rs else [0,1,2,4,5],args):wire(n,i,x)\n        n.parm(\'clamp\' if rs else \'doclamp\').set(clamp)\n        return n\n    def calc(op,args,c,label):\n        mx,red={\'ADD\':(\'add\',\'Add\'),\'SUBTRACT\':(\'subtract\',\'Sub\'),\'MULTIPLY\':(\'multiply\',\'Mul\'),\'DIVIDE\':(\'divide\',\'Div\'),\'MINIMUM\':(\'min\',\'Min\'),\'MAXIMUM\':(\'max\',\'Max\'),\'POWER\':(\'power\',\'Pow\'),\'ABSOLUTE\':(\'absval\',\'Abs\'),\'SQRT\':(\'sqrt\',\'Sqrt\'),\'FLOOR\':(\'floor\',\'Floor\'),\'SINE\':(\'sin\',\'Sin\'),\'COSINE\':(\'cos\',\'Cos\')}[op]\n        n=make(mx,\'RSMath\'+red+(\'Vector\' if c else \'\'),label,c)\n        for i,arg in enumerate(args):wire(n,i,arg,c)\n        return n\n    def emit(key,c):\n        if (key,c) in memo:return memo[key,c]\n        d=g[\'nodes\'][key];t=d[\'type\'];label=key+\'_\'+d[\'name\']\n        before=set(owner.children())\n        if t==\'TEX_IMAGE\':\n            path=\'$HIP/\'+d[\'file\']\n            if not c:\n                tex=emit(key,True)\n                if rs:\n                    n=make(\'\',\'RSMathDotVector\',label+\'_Luma\')\n                    n.setInput(0,tex);setval(n,\'input2\',[.2126,.7152,.0722])\n                else:\n                    lum=make(\'luminance\',\'\',label+\'_Luma\');lum.setInput(0,tex)\n                    n=make(\'extract\',\'\',label+\'_Scalar\');n.setInput(0,lum);n.parm(\'index\').set(0)\n            else:\n                n=make(\'image\',\'TextureSampler\',label)\n                if rs:n.setParms({\'tex0\':path,\'tex0_colorSpace\':\'sRGB\' if d[\'srgb\'] else \'Raw\'})\n                else:n.setParms({\'signature\':\'color3\',\'file\':path,\'filecolorspace\':\'srgb_texture\' if d[\'srgb\'] else \'Raw\'})\n        elif t==\'AMBIENT_OCCLUSION\':\n            n=make(\'ambientocclusion\',\'AmbientOcclusion\',label)\n            if rs:\n                n.setParms({\'maxDistance\':d[\'distance\'],\'numSamples\':d[\'samples\'],\'sameObjectOnly\':d[\'local\']})\n                if not c:\n                    split=make(\'\',\'RSVectorToScalars\',label+\'_Factor\')\n                    split.setInput(0,n);n=split\n            else:\n                n.parm(\'maxdistance\').set(d[\'distance\'] or 1e38)\n                if c:\n                    conv=make(\'convert\',\'\',label+\'_Color\');conv.parm(\'signature\').set(\'floatcolor3\');conv.setInput(0,n);n=conv\n        elif t==\'NORMAL_MAP\':\n            n=make(\'normalmap\',\'BumpMap\',label)\n            if rs:n.parm(\'inputType\').set(\'1\')\n            wire(n,0,d[\'color\'],True);n.parm(\'scale\').set(d[\'scale\'])\n        elif t==\'TEX_NOISE\' and d.get(\'coord\'):\n            pos=make(\'geompropvalue\',\'RSUserDataVector\',label+\'_Object\')\n            if rs:\n                pos.parm(\'attribute\').set(d[\'coord\'])\n                n=make(\'\',\'rsOSL\',label)\n                n.parm(\'RS_osl_source\').set(1)\n                n.parm(\'RS_osl_code\').set(JD_FBM)\n                n.parm(\'RS_osl_compile\').pressButton()\n                if \'Coordinates\' not in n.inputNames():raise RuntimeError(n.parm(\'RS_osl_messages\').eval())\n                n.setNamedInput(\'Coordinates\',pos,0)\n                n.setParms({\'Scale\':d[\'scale\'],\'Detail\':d[\'detail\'],\'Roughness\':d[\'rough\'],\'Lacunarity\':d[\'lac\']})\n                setval(n,\'Stretch\',d[\'stretch\']);setval(n,\'Offset\',d[\'offset\'])\n            else:\n                pos.setParms({\'signature\':\'vector3\',\'geomprop\':d[\'coord\']})\n                for op,vec in [(\'multiply\',d[\'stretch\']),(\'add\',d[\'offset\']),(\'multiply\',[d[\'scale\']]*3)]:\n                    if op==\'add\' and not any(vec):continue\n                    opnode=make(op,\'\',label+\'_\'+op)\n                    opnode.parm(\'signature\').set(\'vector3\')\n                    opnode.setInput(0,pos);setval(opnode,\'in2\',vec);pos=opnode\n                def fbm(count):\n                    f=make(\'fractal3d\',\'\',label+\'_FBM\')\n                    weight=sum(d[\'rough\']**i for i in range(count))\n                    f.setParms({\'octaves\':count,\'diminish\':d[\'rough\'],\'lacunarity\':d[\'lac\'],\'amplitude\':.5/weight})\n                    f.setNamedInput(\'position\',pos,0)\n                    return f\n                octaves=int(d[\'detail\'])+1\n                frac=d[\'detail\']%1\n                val=fbm(octaves)\n                if frac:val=mix(val,fbm(octaves+1),frac,False,label+\'_Detail\')\n                n=calc(\'ADD\',[val,.5],False,label+\'_Normalize\')\n                if c:\n                    conv=make(\'convert\',\'\',label+\'_Color\');conv.parm(\'signature\').set(\'floatcolor3\');conv.setInput(0,n);n=conv\n        elif t in (\'TEX_NOISE\',\'TEX_VORONOI\'):\n            vor=t==\'TEX_VORONOI\'\n            n=make(\'unifiednoise3d\',\'MaxonNoise\',label)\n            freq=[v*d[\'scale\'] for v in d[\'stretch\']]\n            offset=[v*d[\'scale\'] for v in d[\'offset\']]\n            if rs:\n                n.setParms({\'noise_type\':\'27\' if vor else \'8\',\'coord_source\':\'2\',\'octaves\':max(1,d[\'detail\']+1),\'gain\':d[\'rough\'],\'lacunarity\':d[\'lac\']})\n                setval(n,\'coord_scale\',[1/max(.00001,abs(v)) for v in freq])\n                setval(n,\'coord_offset\',offset)\n                setval(n,\'coord_rotation\',[math.degrees(v) for v in d[\'rotation\']])\n                if not c:\n                    split=make(\'\',\'RSVectorToScalars\',label+\'_Fac\');split.setInput(0,n);n=split\n            else:\n                pos=make(\'position\',\'\',label+\'_Position\');pos.parm(\'space\').set(\'object\')\n                for i,angle in enumerate(d[\'rotation\']):\n                    if angle:\n                        rot=make(\'rotate3d\',\'\',label+\'_Rotate\')\n                        rot.setInput(0,pos);setval(rot,\'axis\',[int(i==j) for j in range(3)])\n                        rot.parm(\'amount\').set(math.degrees(angle));pos=rot\n                n.setInput(0,pos)\n                n.setParms({\'type\':2 if vor else 3,\'octaves\':max(1,int(d[\'detail\'])+1),\'diminish\':d[\'rough\'],\'lacunarity\':d[\'lac\'],\'outmin\':0,\'outmax\':1})\n                setval(n,\'freq\',freq);setval(n,\'offset\',offset)\n                if c:\n                    conv=make(\'convert\',\'\',label+\'_Color\');conv.parm(\'signature\').set(\'floatcolor3\');conv.setInput(0,n);n=conv\n        elif t==\'VALTORGB\':\n            stops=d[\'stops\']\n            if rs:\n                n=make(\'\',\'RSRamp\' if c else \'RSScalarRamp\',label)\n                wire(n,0,d[\'fac\']);n.parm(\'inputSource\').set(\'1\')\n                n.parm(\'ramp_interp\').set({\'CONSTANT\':\'0\',\'EASE\':\'2\'}.get(d[\'interp\'],\'1\'))\n                vals=[tuple(v) if isinstance(v,list) else (v,)*3 for _,v in stops] if c else [scalar(v) for _,v in stops]\n                n.parm(\'ramp\').set(hou.Ramp([hou.rampBasis.Linear]*len(vals),[p for p,v in stops],vals))\n            else:\n                n=stops[0][1]\n                for (a,_),(b,v) in zip(stops,stops[1:]):\n                    if d[\'interp\']==\'CONSTANT\':a=b-.00001\n                    fac=remap([d[\'fac\'],a,max(b,a+.000001),0,1],True,label+\'_Interval\')\n                    n=mix(n,v,fac,c,label)\n        elif t in (\'MIX\',\'MIX_RGB\'):\n            b=d[\'b\'] if d[\'op\']==\'MIX\' else calc(d[\'op\'],[d[\'a\'],d[\'b\']],c,label+\'_Blend\')\n            n=mix(d[\'a\'],b,d[\'fac\'],c,label)\n        elif t==\'BUMP\':\n            n=make(\'bump\',\'BumpMap\',label);wire(n,0,d[\'height\'],rs);n.parm(\'scale\').set(d[\'scale\'])\n            if \'base\' in d:\n                base=emit(d[\'base\'],False)\n                if rs:\n                    comb=make(\'\',\'BumpBlender\',label+\'_Stack\')\n                    comb.setParms({\'additive\':1,\'bumpWeight0\':1})\n                    comb.setInput(0,base);comb.setInput(1,n);n=comb\n                else:n.setNamedInput(\'normal\',base,0)\n        elif t in (\'VALUE\',\'RGB\'):\n            n=make(\'constant\',\'RSColorConstant\' if c else \'RSScalarConstant\',label,c)\n            wire(n,0,d[\'value\'],c)\n        else:\n            args=d[\'args\']\n            if t==\'MAP_RANGE\':n=remap(args,d[\'clamp\'],label)\n            else:\n                if d[\'op\']==\'MULTIPLY_ADD\':n=calc(\'ADD\',[calc(\'MULTIPLY\',args[:2],False,label+\'_Mul\'),args[2]],False,label)\n                else:n=calc(d[\'op\'],args,False,label)\n                if d[\'clamp\']:n=remap([n,0,1,0,1],True,label+\'_Clamp\')\n            if c and not rs:\n                conv=make(\'convert\',\'\',label+\'_Color\');conv.parm(\'signature\').set(\'floatcolor3\');conv.setInput(0,n);n=conv\n        for child in set(owner.children())-before:\n            if not child.userData(\'jd_source\'):\n                child.setUserData(\'jd_source\',key)\n                child.setComment(d[\'group\']+\' / \'+d[\'name\'])\n        memo[key,c]=n\n        return n\n    for tag,mx,red,c in [(\'color\',\'base_color\',\'base_color\',True),(\'rough\',\'specular_roughness\',\'refl_roughness\',False),(\'metal\',\'metalness\',\'metalness\',False),(\'glow\',\'emission_color\',\'emission_color\',True),(\'strength\',\'emission\',\'emission_weight\',False),(\'normal\',\'normal\',\'bump_input\',False),(\'coat\',\'coat\',\'coat_weight\',False),(\'coatrough\',\'coat_roughness\',\'coat_roughness\',False),(\'ior\',\'specular_IOR\',\'refl_ior\',False),(\'transmission\',\'transmission\',\'refr_weight\',False)]:\n        slot=red if rs else mx\n        if rs and \'strength\' in g[\'roots\'] and tag in (\'glow\',\'strength\'):\n            if tag==\'glow\':\n                light=calc(\'MULTIPLY\',[g[\'roots\'].get(\'glow\',m[\'glow\']),g[\'roots\'][\'strength\']],True,\'Emission\')\n                surface.parm(\'emission_weight\').set(1)\n                wire(surface,slot,light,True)\n            continue\n        if tag in g[\'roots\']:wire(surface,slot,g[\'roots\'][tag],c)\n        elif tag in (\'coat\',\'coatrough\',\'ior\',\'transmission\') and tag in m:setval(surface,slot,m[tag])\n    boxes={}\n    for n in owner.children():\n        key=n.userData(\'jd_source\')\n        if not key:continue\n        d=g[\'nodes\'][key]\n        group=d[\'group\']\n        if group and g.get(\'options\',{}).get(\'groups\',True):\n            if group not in boxes:\n                boxes[group]=owner.createNetworkBox();boxes[group].setComment(group)\n            boxes[group].addItem(n)\n    return boxes\n\ndef arrange(owner,surface,g,boxes):\n    owner.layoutChildren()\n    if g.get(\'options\',{}).get(\'layout\',True) and \'origin\' in g:\n        x,y=g[\'origin\']\n        taken=[n.position() for n in owner.children() if not n.userData(\'jd_source\')]\n        for n in owner.children():\n            key=n.userData(\'jd_source\')\n            if not key:continue\n            a,b=g[\'nodes\'][key][\'xy\']\n            pos=surface.position()+hou.Vector2(min(-3,(a-x)/85),(b-y)/95)\n            while any(abs(v[0]-pos[0])<2.5 and abs(v[1]-pos[1])<1.1 for v in taken):\n                pos+=hou.Vector2(0,-1.4)\n            taken.append(pos)\n            n.setPosition(pos)\n    for box in boxes.values():box.fitAroundContents()\n\n"""Standalone Hython worker for JD BlenderBridge. Run only in a new process."""\nimport hou, json, sys, os, voptoolutils\nfrom pathlib import Path\nfrom pxr import Usd,UsdGeom,UsdShade,Sdf\n\ndef check(stage,meta):\n    assert stage and stage.GetDefaultPrim(), "No defaultPrim"\n    counts=dict(proxy=0,mesh=0,bindings=0,materials=0,textures=0,noise_coordinates=0)\n    checked=set()\n    noise={key:{n[\'coord\'] for n in mat.get(\'graph\',{}).get(\'nodes\',{}).values() if n.get(\'coord\')} for key,mat in meta[\'materials\'].items()}\n    for p in stage.Traverse():\n        if p.GetPath().HasPrefix(\'/\'+stage.GetDefaultPrim().GetName()+\'/geo/proxy\'):\n            if p.IsA(UsdGeom.Mesh):\n                assert UsdGeom.Imageable(p).ComputePurpose()==\'proxy\'\n                counts[\'proxy\']+=1\n            continue\n        if p.IsA(UsdGeom.Mesh):\n            assert UsdGeom.Imageable(p).ComputePurpose()==\'render\',str(p.GetPath())\n            counts[\'mesh\']+=1\n            if meta.get(\'bake_pbr\',True):assert UsdGeom.PrimvarsAPI(p).GetPrimvar(\'st\').HasValue(),str(p.GetPath())\n        if p.GetName().startswith(\'JDMat_\'):\n            mat=UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]\n            assert mat and mat.GetPrim().GetName()==p.GetName()[6:],str(p.GetPath())\n            parent=p.GetParent()\n            for coord in noise.get(p.GetName()[6:],()):\n                marker=(parent.GetPath(),coord)\n                if marker in checked:continue\n                pv=UsdGeom.PrimvarsAPI(parent).GetPrimvar(coord)\n                if not pv or not pv.HasValue() or pv.GetInterpolation()==\'constant\':\n                    raise RuntimeError(\'Missing noise coordinates \'+str(marker))\n                checked.add(marker)\n                counts[\'noise_coordinates\']+=1\n            counts[\'bindings\']+=1\n        if p.IsA(UsdShade.Material):\n            for context in [\'mtlx\',\'Redshift\']:\n                assert UsdShade.Material(p).ComputeSurfaceSource(context)[0],str(p.GetPath())+context\n            counts[\'materials\']+=1\n        if p.IsA(UsdShade.Shader):\n            for a in p.GetAttributes():\n                if a.GetTypeName()==Sdf.ValueTypeNames.Asset:\n                    v=a.Get()\n                    if v and v.path:\n                        assert v.resolvedPath or Path(v.path).is_file(),v.path\n                        counts[\'textures\']+=1\n    print(\'JD CHECK\',counts,flush=True)\n    assert counts[\'proxy\']>0 and counts[\'mesh\']==meta[\'meshes\'] and counts[\'bindings\']==meta[\'bindings\']\n    assert counts[\'materials\']==len(meta[\'materials\'])\n    if not meta.get(\'bake_pbr\',True) and not meta.get(\'include_images\'):assert counts[\'textures\']==0\n    assert counts[\'textures\']>=2*sum(len(m[\'maps\']) for m in meta[\'materials\'].values())\n    return counts\n\ndef material_plan(lib,meta):\n    plan=[]\n    for key,m in meta[\'materials\'].items():\n        graph=m.get(\'graph\',{})\n        for rs in (False,True):\n            owner=lib.node(key+(\'_Redshift\' if rs else \'_Karma\'))\n            surface=next(n for n in owner.children() if n.type().name()==(\'redshift::StandardMaterial\' if rs else \'mtlxstandard_surface\'))\n            slots=dict(color=\'base_color\',rough=\'refl_roughness\' if rs else \'specular_roughness\',metal=\'metalness\',\n                       glow=\'emission_color\',strength=\'emission_color\' if rs else \'emission\',normal=\'bump_input\' if rs else \'normal\',\n                       coat=\'coat_weight\' if rs else \'coat\',coatrough=\'coat_roughness\',ior=\'refl_ior\' if rs else \'specular_IOR\',\n                       transmission=\'refr_weight\' if rs else \'transmission\')\n            roots={slots[k]:v for k,v in graph.get(\'roots\',{}).items()}\n            links=[];params=[];images=[]\n            # Only paths reachable from Blender\'s surface are required.\n            pending=list(graph.get(\'roots\',{}).values());required=set()\n            sources=graph.get(\'nodes\',{})\n            while pending:\n                token=pending.pop()\n                if token in required:continue\n                required.add(token)\n                for field,v in sources[token].items():\n                    if field in (\'name\',\'type\',\'group\',\'file\',\'space\'):continue\n                    for x in v if isinstance(v,list) else [v]:\n                        if isinstance(x,str) and x in sources:pending.append(x)\n            images=[Path(sources[x][\'file\']).name for x in required if sources[x][\'type\']==\'TEX_IMAGE\']\n            for n in owner.children():\n                for conn in n.inputConnections():\n                    links.append((n.path(),conn.inputIndex(),conn.inputNode().path(),conn.outputIndex()))\n                src=graph.get(\'nodes\',{}).get(n.userData(\'jd_source\'),{})\n                if src.get(\'coord\'):\n                    kind=n.type().name()\n                    if kind==\'redshift::RSUserDataVector\':params.append((n.path(),\'attribute\',src[\'coord\']))\n                    if kind==\'mtlxgeompropvalue\':params.append((n.path(),\'geomprop\',src[\'coord\']))\n                    if kind==\'redshift::rsOSL\':\n                        for parm,field in [(\'Scale\',\'scale\'),(\'Detail\',\'detail\'),(\'Lacunarity\',\'lac\'),(\'Roughness\',\'rough\'),(\'Stretch\',\'stretch\'),(\'Offset\',\'offset\')]:\n                            params.append((n.path(),parm,src[field]))\n                if n.type().name() in (\'redshift::TextureSampler\',\'mtlximage\'):\n                    params.append((n.path(),\'tex0\' if rs else \'file\',\'$HIP/\'+src[\'file\']))\n                    params.append((n.path(),\'tex0_colorSpace\' if rs else \'filecolorspace\',(\'sRGB\' if rs else \'srgb_texture\') if src[\'srgb\'] else \'Raw\'))\n                if src.get(\'type\')==\'AMBIENT_OCCLUSION\' and n.type().name() in (\'mtlxambientocclusion\',\'redshift::AmbientOcclusion\'):\n                    params.append((n.path(),\'maxDistance\' if rs else \'maxdistance\',src[\'distance\'] if rs else src[\'distance\'] or 1e38))\n            for tag,slot in slots.items():\n                if rs and tag==\'strength\' and \'strength\' not in graph.get(\'roots\',{}):slot=\'emission_weight\'\n                if slot not in roots and tag!=\'normal\' and tag in m:\n                    params.append((surface.path(),slot,m[tag]))\n            plan.append((key,rs,surface.path(),roots,links,params,images))\n    return plan\n\ndef audit(plan,repair):\n    import math\n    fixes=[]\n    for key,rs,path,roots,links,params,images in plan:\n        for dest,i,src,j in links:\n            n=hou.node(dest)\n            if not any(c.inputIndex()==i and c.inputNode().path()==src and c.outputIndex()==j for c in n.inputConnections()):\n                if not repair:raise RuntimeError(\'Broken shader link \'+dest)\n                n.setInput(i,hou.node(src),j);fixes.append(dest+\' input \'+str(i))\n        for dest,k,value in params:\n            n=hou.node(dest)\n            if isinstance(value,str):\n                p=n.parm(k)\n                actual=p.unexpandedString() if value.startswith(\'$HIP\') else p.evalAsString()\n                ok=actual==value\n            else:\n                p=n.parmTuple(k)\n                if p is None:raise RuntimeError(\'Missing shader parameter \'+dest+\'/\'+k)\n                value=value if isinstance(value,list) else [value]\n                ok=all(math.isclose(a,b,rel_tol=1e-5,abs_tol=1e-6) for a,b in zip(p.eval(),value))\n            if not ok:\n                if not repair:raise RuntimeError(\'Invalid shader parameter \'+dest+\'/\'+k)\n                print(\'JD_REPAIR\',dest,k,value,flush=True);p.set(value);fixes.append(dest+\'/\'+k)\n        surface=hou.node(path)\n        for slot,source in roots.items():\n            child=surface.input(surface.inputNames().index(slot))\n            if not child or source not in {n.userData(\'jd_source\') for n in (child,)+child.inputAncestors()}:\n                raise RuntimeError(\'Missing Blender branch \'+path+\'/\'+slot)\n    return fixes\n\ndef verify_usd(stage,plan):\n    shaders={}\n    for prim in stage.Traverse():\n        if not prim.IsA(UsdShade.Shader):continue\n        shader=UsdShade.Shader(prim)\n        ident=shader.GetIdAttr().Get() or \'\'\n        if ident not in (\'ND_standard_surface_surfaceshader\',\'redshift::StandardMaterial\'):continue\n        parent=prim.GetParent()\n        while parent and not parent.IsA(UsdShade.Material):parent=parent.GetParent()\n        if parent:shaders[parent.GetName(),ident.startswith(\'redshift\')]=shader\n    for key,rs,path,roots,links,params,images in plan:\n        shader=shaders[key,rs]\n        for slot in roots:\n            if not shader.GetInput(slot).HasConnectedSource():raise RuntimeError(\'Disconnected USD \'+key+\'/\'+slot)\n        stack=[shader.GetPrim()];seen=set();files=set()\n        while stack:\n            p=stack.pop()\n            if not p or p.GetPath() in seen:continue\n            seen.add(p.GetPath())\n            for a in p.GetAttributes():\n                if a.GetTypeName()==Sdf.ValueTypeNames.Asset and a.Get() and a.Get().resolvedPath:\n                    files.add(Path(a.Get().resolvedPath).name)\n                stack.extend(stage.GetPrimAtPath(x.GetPrimPath()) for x in a.GetConnections())\n        if set(images)-files:raise RuntimeError(\'Missing USD textures \'+key+str(set(images)-files))\n\n\ndef build(folder):\n    meta=json.loads((folder/\'manifest.json\').read_text(encoding=\'utf8\'))\n    name=meta[\'asset\']\n    assert not hou.isUIAvailable() and not hou.node(\'/stage\').children()\n    if \'redshift::StandardMaterial\' not in hou.vopNodeTypeCategory().nodeTypes():\n        raise RuntimeError(\'Redshift plugin missing for \'+hou.applicationVersionString())\n    hou.setFps(meta[\'fps\'])\n    hou.setFrame(meta[\'frame\'])\n    ext={\'Commercial\':\'hip\',\'Indie\':\'hiplc\',\'Apprentice\':\'hipnc\'}.get(str(hou.licenseCategory()).split(\'.\')[-1])\n    if not ext:raise RuntimeError(str(hou.licenseCategory()))\n    hip=folder/(name+\'_Component.\'+ext)\n    if hip.exists():raise FileExistsError(hip)\n    hou.hipFile.setName(hip.as_posix())\n    s=hou.node(\'/stage\')\n    g=s.createNode(\'componentgeometry\',\'JD_Geometry\')\n    g.setParms({\'sourceinput\':0,\'partitionattribs\':\'materialBind\',\'prefixpartitionsubsets\':0})\n    geo=g.node(\'sopnet/geo\')\n    source=geo.createNode(\'usdimport\',\'LOAD_\'+name)\n    source.setParms({\'filepath1\':\'$HIP/\'+name+\'_geometry.usdc\',\'primpattern\':\'/Geometry/**/O_*\'})\n    render=source.createOutputNode(\'unpackusd::2.0\',\'RENDER_full_resolution\')\n    render.setParms({\'output\':1,\'addnameattrib\':0,\'addfilepathattrib\':0})\n    proxy=render.createOutputNode(\'polyreduce::2.0\',\'PROXY_PolyReduce_30pct\')\n    proxy.setParms({\'target\':0,\'percentage\':30.0})\n    geo.node(\'default\').setInput(0,render)\n    fallback=geo.createNode(\'switch\',\'Keep_original_if_proxy_empty\')\n    fallback.setInput(0,proxy)\n    fallback.setInput(1,render)\n    fallback.parm(\'input\').setExpression(\'nprims("../PROXY_PolyReduce_30pct") == 0\',hou.exprLanguage.Hscript)\n    geo.node(\'proxy\').setInput(0,fallback)\n    geo.layoutChildren()\n    lib=s.createNode(\'materiallibrary\',\'JD_Materials\')\n    lib.bypass(True)\n    lib.parm(\'materials\').set(0)\n    library={\'matpathprefix\':\'/ASSET/mtl/\'}\n    bindings={}\n    assign=s.createNode(\'componentmaterial\',\'JD_Bindings\')\n\n    assign.parm(\'nummaterials\').set(len(meta[\'materials\']))\n    for i,(key,m) in enumerate(meta[\'materials\'].items(),1):\n        if i==1 or i%5==0 or i==len(meta[\'materials\']):\n            print(\'JD_PROGRESS\',i,len(meta[\'materials\']),flush=True)\n        karma=voptoolutils._setupMtlXBuilderSubnet(destination_node=lib,name=key+\'_Karma\',\n            mask=voptoolutils.KARMAMTLX_TAB_MASK,folder_label=\'Karma Material Builder\',render_context=\'kma\')\n        red=lib.createNode(\'rs_usd_material_builder\',key+\'_Redshift\')\n        for builder in (karma,red):builder.setMaterialFlag(False)\n        members=[karma,red]\n        def node(t,label):\n            owner=red if t.startswith(\'redshift::\') else karma\n            return owner.createNode(t,label)\n        k=next(n for n in karma.children() if n.type().name()==\'mtlxstandard_surface\')\n        r=node(\'redshift::StandardMaterial\',\'RS\')\n        out=next(n for n in red.children() if n.type().name()==\'redshift_usd_material\')\n        default=out.input(0)\n        out.setInput(0,r)\n        if default and not default.outputs():default.destroy()\n        for o,rough,metal,em in [(k,\'specular_roughness\',\'metalness\',\'emission\'),(r,\'refl_roughness\',\'metalness\',\'emission_weight\')]:\n            o.parmTuple(\'base_color\').set(m[\'color\'])\n            o.parmTuple(\'emission_color\').set(m[\'glow\'])\n            o.setParms({rough:m[\'rough\'],metal:m[\'metal\'],em:m[\'strength\']})\n        if m.get(\'graph\'):\n            kb=procedural(m,k,False);rb=procedural(m,r,True)\n        for tag,file in m[\'maps\'].items():\n            path=\'$HIP/\'+file\n            kt=node(\'mtlximage\',\'MX_\'+tag)\n            kt.setParms({\'signature\':{\'color\':\'color3\',\'rough\':\'default\',\'metal\':\'default\',\'normal\':\'vector3\'}[tag],\'file\':path,\'filecolorspace\':\'srgb_texture\' if tag==\'color\' else \'Raw\'})\n            rt=node(\'redshift::TextureSampler\',\'RS_\'+tag)\n            rt.setParms({\'tex0\':path,\'tex0_colorSpace\':\'sRGB\' if tag==\'color\' else \'Raw\'})\n            if tag==\'normal\':\n                kn=node(\'mtlxnormalmap\',\'MX_NormalMap\');kn.setInput(0,kt);kn.parm(\'scale\').set(m[\'normal\'])\n                rn=node(\'redshift::BumpMap\',\'RS_NormalMap\');rn.setParms({\'inputType\':\'1\',\'scale\':m[\'normal\']});rn.setNamedInput(\'input\',rt,0)\n                k.setNamedInput(\'normal\',kn,0);r.setNamedInput(\'bump_input\',rn,0)\n            elif tag==\'metal\':\n                k.setNamedInput(\'metalness\',kt,0);r.setNamedInput(\'metalness\',rt,0)\n            elif tag==\'rough\':\n                k.setNamedInput(\'specular_roughness\',kt,0);r.setNamedInput(\'refl_roughness\',rt,0)\n            else:\n                if m[\'tint\']:\n                    km=node(\'mtlxmultiply\',\'MX_Tint\');km.parm(\'signature\').set(\'color3\');km.setInput(0,kt);km.parmTuple(\'in2_color3\').set(m[\'tint\'])\n                    rm=node(\'redshift::RSMathMulVector\',\'RS_Tint\');rm.setInput(0,rt);rm.parmTuple(\'input2\').set(m[\'tint\']);kt,rt=km,rm\n                k.setNamedInput(\'base_color\',kt,0);r.setNamedInput(\'base_color\',rt,0)\n        if m.get(\'graph\'):\n            arrange(karma,k,m[\'graph\'],kb);arrange(red,r,m[\'graph\'],rb)\n        else:\n            for builder in members:builder.layoutChildren()\n        c=lib.createNode(\'collect\',key);c.setInput(0,karma,0);c.setInput(1,red,0);c.setMaterialFlag(True)\n        library.update({\'matnode\'+str(i):c.name(),\'matpath\'+str(i):\'/ASSET/mtl/\'+key})\n        bindings.update({\'primpattern\'+str(i):\'/ASSET/geo/**/JDMat_\'+key,\'matspecpath\'+str(i):\'/ASSET/mtl/\'+key})\n        x,y=((i-1)%2)*16,-((i-1)//2)*7\n        karma.setPosition(hou.Vector2(x,y));red.setPosition(hou.Vector2(x+6,y))\n        c.setPosition(hou.Vector2(x+3,y-2.5))\n        box=lib.createNetworkBox();box.setComment(key+\' | Karma + Redshift\')\n        for o in members+[c]:box.addItem(o)\n        box.fitAroundContents()\n    print(\'JD_BIND\',flush=True)\n    lib.parm(\'materials\').set(len(meta[\'materials\']))\n    lib.setParms(library)\n    assign.setParms(bindings)\n    lib.bypass(False)\n    assign.setInput(0,g);assign.setInput(1,lib)\n    end=s.createNode(\'componentoutput\',name);end.setInput(0,assign)\n    end.parm(\'lopoutput\').set(\'$HIP/component/\'+name+\'.usd\')\n    for layer in (\'geo\',\'mtl\',\'payload\',\'extra\'):\n        end.parm(layer+\'layer\').set(name+\'_\'+layer+\'.usdc\')\n    end.parm(\'localize\').set(0)\n    end.setDisplayFlag(True);s.layoutChildren()\n    print(\'JD_COOK\',flush=True)\n    stage=end.stage()\n    for o in [g,lib,assign,end]:\n        print(o.name(),o.errors(),o.warnings(),flush=True)\n        if o.errors():raise RuntimeError(o.errors())\n    check(stage,meta)\n    del stage\n    if not meta[\'bake_pbr\']:plan=material_plan(lib,meta)\n    print(\'JD_SAVE\',flush=True)\n    hou.hipFile.save(hip.as_posix())\n    if not meta[\'bake_pbr\']:\n        endpath=end.path()\n        hou.hipFile.load(str(hip),suppress_save_prompt=True,ignore_load_warnings=True)\n        fixes=audit(plan,True)\n        if fixes:\n            hou.hipFile.save(str(hip),save_to_recent_files=False)\n            hou.hipFile.load(str(hip),suppress_save_prompt=True,ignore_load_warnings=True)\n        audit(plan,False)\n        end=hou.node(endpath)\n    end.parm(\'execute\').pressButton()\n    if end.errors():raise RuntimeError(end.errors())\n    result=folder/\'component\'/(name+\'.usd\')\n    usd=Usd.Stage.Open(result.as_posix())\n    assert UsdGeom.GetStageUpAxis(usd)==\'Y\' and UsdGeom.GetStageMetersPerUnit(usd)==1\n    counts=check(usd,meta)\n    if not meta[\'bake_pbr\']:\n        verify_usd(usd,plan)\n        report=dict(counts=counts,builders=len(plan),repairs=fixes,verified=True,\n                    warnings={k:v[\'graph\'][\'warnings\'] for k,v in meta[\'materials\'].items() if v.get(\'graph\',{}).get(\'warnings\')})\n        (folder/\'material_check.json\').write_text(json.dumps(report,indent=2),encoding=\'utf8\')\n    else:\n        (folder/\'material_check.json\').write_text(json.dumps(dict(counts=counts,mode=\'baked\',procedural_audit=False)),encoding=\'utf8\')\n    print(\'JD COMPLETE\',hip,result)\n\nif __name__==\'__main__\':build(Path(sys.argv[1]).resolve())\n\n\n\n'
    def jd_image(im,folder,asset,cache):
        im=im.original
        if im in cache:return cache[im]
        if im.source!='FILE':raise ValueError('Expected single file texture: '+im.name)
        packed=im.packed_file
        src=Path(bpy.path.abspath(im.filepath,library=im.library))
        if not packed and not src.is_file():raise ValueError('Missing texture: '+im.name+' '+str(src))
        ext=src.suffix if not packed else {'JPEG':'.jpg','OPEN_EXR':'.exr','TIFF':'.tif','TARGA':'.tga','TARGA_RAW':'.tga'}.get(im.file_format,'.'+im.file_format.lower())
        dest=folder/'tex'/(asset+'_'+str(len(cache)+1).zfill(3)+'_'+jd_id(src.stem or im.name)[:90]+ext)
        dest.parent.mkdir(exist_ok=True)
        if packed:dest.write_bytes(packed.data)
        else:shutil.copyfile(src,dest)
        cache[im]=dest.relative_to(folder).as_posix()
        return cache[im]

    def jd_graph(material,info,copy_image):
        """Serialize only reachable nodes. Group instances carry their own socket bindings."""
        graph=info['graph']=dict(nodes={},roots={},warnings=[])
        nodes,roots,warnings=graph.values()
        def warn(msg):
            if msg not in warnings:warnings.append(msg)
        def default(s):
            v=getattr(s,'default_value',0.)
            return float(v) if isinstance(v,(int,float)) else list(v)[:3]
        def resolve(s,path):
            for _ in range(80):
                if not s or not s.is_linked:return None,path,s
                out=s.links[0].from_socket
                n=out.node
                if n.mute:
                    s=next((l.from_socket for l in n.internal_links if l.to_socket==out),None)
                elif n.type=='REROUTE':s=n.inputs[0]
                elif n.type=='GROUP' and n.node_tree:
                    go=next((o for o in n.node_tree.nodes if o.type=='GROUP_OUTPUT' and o.is_active_output),None)
                    s=next((x for x in go.inputs if x.identifier==out.identifier),None) if go else None
                    path=path+(n,)
                elif n.type=='GROUP_INPUT' and path:
                    s=next((x for x in path[-1].inputs if x.identifier==out.identifier),None)
                    path=path[:-1]
                else:return out,path,s
            warn('Group depth exceeded')
            return None,path,None
        def read(s,path):
            out,path,leaf=resolve(s,path)
            if not out:return default(leaf or s)
            n=out.node
            typ=n.type
            def skip(reason):
                warn(n.name+' / '+out.name+': '+reason)
                return default(s)
            if typ=='TEX_IMAGE' and not copy_image:return skip('Image Texture skipped')
            key='/'.join(str(x.as_pointer()) for x in (*path,n,out))
            if key in seen:return seen[key]
            def inp(k):return read(n.inputs[k],path)
            def fixed(k):
                v=inp(k)
                if isinstance(v,str):
                    warn(n.name+': dynamic '+str(k)+' replaced by default')
                    return default(n.inputs[k])
                return v
            data={}
            if typ=='TEX_IMAGE':
                if not n.image:return skip('empty image')
                if out.name!='Color':return skip('alpha output unsupported')
                if n.image.source!='FILE':return skip('only single images supported')
                if n.projection!='FLAT' or n.inputs['Vector'].is_linked:warn(n.name+': using default st UV')
                if n.extension!='REPEAT' or n.interpolation!='Linear':warn(n.name+': using repeat and linear filtering')
                space=n.image.colorspace_settings.name
                if space not in ('sRGB','Non-Color','Raw','Linear Rec.709'):warn(n.name+': treating '+space+' as raw')
                data.update(file=copy_image(n.image),srgb=space=='sRGB',space=space)
            elif typ=='AMBIENT_OCCLUSION':
                if out.name!='AO' or n.inside:return skip('only exterior AO factor supported')
                data.update(distance=fixed('Distance'),samples=n.samples,local=n.only_local)
                if n.only_local or n.inputs['Normal'].is_linked:warn(n.name+': AO normal or local scope approximated')
            elif typ=='NORMAL_MAP':
                color=inp('Color')
                if not isinstance(color,str):return skip('no normal source')
                if n.space!='TANGENT':warn(n.name+': assuming tangent space')
                data.update(color=color,scale=fixed('Strength'))
            elif typ in ('VALUE','RGB'):data['value']=default(out)
            elif typ in ('TEX_NOISE','TEX_VORONOI'):
                if out.name not in ('Fac','Factor','Color','Distance'):return skip('unsupported noise output')
                data.update(scale=fixed('Scale'),detail=fixed('Detail') if 'Detail' in n.inputs else 1,
                            rough=fixed('Roughness') if 'Roughness' in n.inputs else .5,
                            lac=fixed('Lacunarity') if 'Lacunarity' in n.inputs else 2,
                            offset=[0]*3,stretch=[1]*3,rotation=[0]*3)
                v,vp,_=resolve(n.inputs['Vector'],path)
                if v and v.node.type=='VECT_MATH' and v.node.operation in ('MULTIPLY','SCALE','ADD','SUBTRACT'):
                    vm=v.node
                    k=vm.inputs['Scale'] if vm.operation=='SCALE' else vm.inputs[1]
                    if not k.is_linked:
                        vector=default(k)
                        if vm.operation=='SCALE':vector=[vector]*3
                        if vm.operation in ('MULTIPLY','SCALE'):data['stretch']=vector
                        else:data['offset']=[x*(-1 if vm.operation=='SUBTRACT' else 1) for x in vector]
                        data['vector_math']=vm.operation
                        v,vp,_=resolve(vm.inputs[0],vp)
                if v and v.node.type=='MAPPING' and 'vector_math' not in data:
                    mp=v.node
                    for name,field in [('Scale','stretch'),('Location','offset'),('Rotation','rotation')]:
                        val=read(mp.inputs[name],vp)
                        if isinstance(val,list):data[field]=val
                        else:warn(mp.name+': dynamic mapping ignored')
                    v,vp,_=resolve(mp.inputs['Vector'],vp)
                if v and (v.node.type!='TEX_COORD' or v.name not in ('Object','Generated')):
                    warn(n.name+': '+v.node.name+' replaced by object position')
                compatible=(typ=='TEX_NOISE' and n.noise_dimensions=='3D' and n.noise_type=='FBM' and n.normalize
                            and not n.inputs['Distortion'].is_linked and not n.inputs['Distortion'].default_value
                            and not any(data['rotation']) and v and v.node.type=='TEX_COORD' and v.name=='Object')
                if compatible:
                    ref=v.node.object
                    data['coord']='jd_local' if not ref else 'jd_ref_'+jd_id(ref.name)[:34]+'_'+hashlib.sha1(ref.name_full.encode()).hexdigest()[:8]
                    if ref:data['inverse']=[list(r) for r in ref.matrix_world.inverted_safe()]
                    if out.name=='Color':warn(n.name+': grayscale fBM color')
                else:warn(n.name+': approximate 3D noise and object coordinates, grayscale output')
            elif typ=='VALTORGB':
                ramp=n.color_ramp
                data.update(fac=inp(0),stops=[[e.position,list(e.color)[:3] if out.name!='Alpha' else e.color[3]] for e in ramp.elements],interp=ramp.interpolation)
                if ramp.interpolation!='LINEAR' or ramp.color_mode!='RGB':warn(n.name+': approximated interpolation')
            elif typ in ('MIX_RGB','MIX'):
                if typ=='MIX' and n.data_type not in ('FLOAT','RGBA'):return skip('unsupported mix type')
                a,b=(1,2) if typ=='MIX_RGB' or n.data_type=='FLOAT' else (6,7)
                op=getattr(n,'blend_type','MIX') if a==6 or typ=='MIX_RGB' else 'MIX'
                if op not in ('MIX','MULTIPLY','ADD','SUBTRACT'):return skip(op)
                data.update(a=inp(a),b=inp(b),fac=inp(0),op=op)
            elif typ=='MATH':
                op=n.operation
                if op not in ('ADD','SUBTRACT','MULTIPLY','DIVIDE','MINIMUM','MAXIMUM','POWER','ABSOLUTE','SINE','COSINE','SQRT','FLOOR','MULTIPLY_ADD'):return skip(op)
                data.update(op=op,args=[inp(i) for i in range(3 if op=='MULTIPLY_ADD' else 1 if op in ('ABSOLUTE','SINE','COSINE','SQRT','FLOOR') else 2)],clamp=n.use_clamp)
            elif typ=='MAP_RANGE' and n.data_type=='FLOAT':
                data.update(args=[inp(i) for i in range(5)],clamp=n.clamp)
                if n.interpolation_type!='LINEAR':warn(n.name+': linear range approximation')
            elif typ=='BUMP':
                if not isinstance((height:=inp('Height')),str):return skip('no procedural height')
                data.update(height=height,scale=fixed('Strength')*fixed('Distance')*(-1 if n.invert else 1))
                if n.inputs['Normal'].is_linked:
                    base=inp('Normal')
                    if isinstance(base,str) and nodes[base]['type'] in ('NORMAL_MAP','BUMP'):data['base']=base
                    else:warn(n.name+': skipped base normal')
            else:return skip('unsupported '+typ)
            ident='N'+str(len(nodes)+1)
            nodes[ident]=dict(type=typ,name=n.label or n.name,group=' / '.join(x.name for x in path),xy=list(n.location),**data)
            seen[key]=ident
            return ident
        seen={}
        output=next((n for n in material.node_tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output),None)
        out,path,_=resolve(output.inputs['Surface'] if output else None,())
        if not out or out.node.type!='BSDF_PRINCIPLED':
            warn('Expected Principled surface, using viewport values')
            return
        bs=out.node
        graph['origin']=list(bs.location)
        names={'Base Color':'color','Roughness':'rough','Metallic':'metal','Emission Color':'glow','Emission Strength':'strength','Normal':'normal','Coat Weight':'coat','Coat Roughness':'coatrough','IOR':'ior','Transmission Weight':'transmission'}
        for s in bs.inputs:
            if s.name not in names:
                if s.is_linked:warn('Unsupported Principled input: '+s.name)
                continue
            tag=names[s.name]
            v=read(s,path)
            if isinstance(v,str) and tag=='normal' and nodes[v]['type'] not in ('BUMP','NORMAL_MAP'):
                warn('Normal requires procedural Bump')
            elif isinstance(v,str):roots[tag]=v
            elif tag!='normal':info[tag]=v
        if output.inputs['Displacement'].is_linked:warn('Displacement not translated')


    import bpy,shutil,subprocess,re
    def jd_id(n):
        return re.sub('[^A-Za-z0-9_]+','_',n).strip('_') or 'Item'

    def jd_unpack(image):
        image=image.original
        if not image.packed_file:return
        if image.source!='FILE' or len(image.packed_files)!=1:
            raise ValueError('Expected a single packed texture: '+image.name)
        raw=image.packed_file.data
        ext={'JPEG':'.jpg','OPEN_EXR':'.exr','TIFF':'.tif','TARGA':'.tga','TARGA_RAW':'.tga'}.get(image.file_format,'.'+image.file_format.lower())
        root=Path(bpy.data.filepath).parent/'textures'
        root.mkdir(exist_ok=True)
        stem=jd_id(Path(image.filepath or image.name).stem)[:80]
        dest=root/(stem+'_'+hashlib.sha256(raw).hexdigest()[:12]+ext)
        try:
            with dest.open('xb') as f:f.write(raw)
        except FileExistsError:
            if dest.read_bytes()!=raw:raise ValueError('Texture conflict: '+str(dest))
        if not image.library:
            image.unpack(method='REMOVE')
            image.filepath=bpy.path.relpath(str(dest))
        return dest

    # Reuse a full UV tile only for shaders independent of the surface.
    def jd_scope(mat,uv,render_uv):
        if not mat or not mat.node_tree:return 'tile'
        tree=mat.node_tree
        out=tree.get_output_node('CYCLES')
        if not out or not out.inputs['Surface'].is_linked:return 'single'
        bs=out.inputs['Surface'].links[0].from_node
        if bs.type!='BSDF_PRINCIPLED' or tree.animation_data:return 'single'
        local=False
        for n in tree.nodes:
            linked={s.name for s in n.outputs if s.is_linked}
            if not linked:continue
            if n.type in {'BSDF_PRINCIPLED','RGB','VALUE','MATH','VECT_MATH','VALTORGB','MIX','MIX_RGB','MAPPING','INVERT','GAMMA','HUE_SAT','RGBTOBW','SEPARATE_COLOR','COMBINE_COLOR','SEPXYZ','COMBXYZ','REROUTE','CURVE_RGB','BRIGHTCONTRAST','CLAMP','MAP_RANGE'}:continue
            if n.type=='UVMAP' and not n.from_instancer and (n.uv_map or render_uv)==uv:continue
            if n.type=='TEX_COORD' and not n.object and not n.from_instancer:
                if linked=={'UV'} and uv==render_uv:continue
                if linked=={'Object'}:local=True;continue
            if n.type=='TEX_IMAGE' and n.projection=='FLAT' and (n.inputs['Vector'].is_linked or uv==render_uv):continue
            if n.type in {'TEX_NOISE','TEX_CHECKER','TEX_VORONOI','TEX_GRADIENT','TEX_WAVE'} and n.inputs['Vector'].is_linked:continue
            if n.type=='NORMAL_MAP' and n.space=='TANGENT' and (n.uv_map or render_uv)==uv:continue
            if n.type in {'BUMP','AMBIENT_OCCLUSION'} or (n.type=='NEW_GEOMETRY' and linked=={'Pointiness'}):
                local=True
                continue
            return 'single'
        return 'local' if local else 'tile'

    def jd_gpu():
        addon=bpy.context.preferences.addons.get('cycles')
        if not addon:return 'CPU'
        prefs=addon.preferences
        for backend in ('OPTIX','CUDA'):
            try:
                prefs.compute_device_type=backend
                devices=prefs.get_devices_for_type(backend)
                card=next((d for d in devices if d.type==backend and '5090' in d.name),None)
                if card:
                    for d in devices:d.use=d.id==card.id
                    return backend+' '+card.name
            except (TypeError,RuntimeError,AttributeError):pass
        return 'CPU'

    def jd_tile(mesh,uv):
        mesh.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0)],[],[(0,1,2,3)])
        layer=mesh.uv_layers.new(name=uv)
        layer.uv.foreach_set('vector',[0.,0.,1.,0.,1.,1.,0.,1.])
        mesh.update()

    def jd_constant_metal(folder,asset,size,value):
        import struct,zlib
        level=max(0,min(255,round(value*255)))
        rel=f'tex/{asset}_Metallic_{level}_{size}.png'
        path=folder/rel
        if not path.exists():
            def chunk(tag,data):
                return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
            header=struct.pack('>IIBBBBB',size,size,8,2,0,0,0)
            data=zlib.compress((bytes(1)+bytes([level])*(3*size))*size,1)
            # Multiple workers may request the same constant. Only its owner writes.
            try:
                with path.open('xb') as stream:
                    stream.write(bytes.fromhex('89504e470d0a1a0a')+chunk(b'IHDR',header)+chunk(b'IDAT',data)+chunk(b'IEND',b''))
            except FileExistsError:pass
        return rel

    def jd_scene_objects(context,selection):
        return [o for o in (context.selected_objects if selection else context.view_layer.objects) if o.type=='MESH' and not o.hide_render and o.visible_get()]


    def jd_bake(context,obj,targets,folder,asset,size,tile,device,advance):
        # Keep the evaluated topology and split normals. Bake all slots in one pass per channel.
        import contextlib
        with contextlib.ExitStack() as stack:
            def own(collection,item):
                stack.callback(collection.remove,item,do_unlink=True)
                return item
            scene=own(bpy.data.scenes,bpy.data.scenes.new('JD_Bake'))
            scene.render.engine='CYCLES'
            scene.cycles.device='CPU' if device=='CPU' else 'GPU'
            scene.cycles.samples=1
            scene.render.use_persistent_data=False
            scene.cycles.use_denoising=False
            scene.frame_set(context.scene.frame_current)
            graph=context.evaluated_depsgraph_get()
            evaluated=obj.evaluated_get(graph)
            matrix=evaluated.matrix_world.copy()
            if tile:
                mesh=own(bpy.data.meshes,bpy.data.meshes.new('JD_Tile'))
                jd_tile(mesh,tile)
                matrix.identity()
            else:
                mesh=own(bpy.data.meshes,bpy.data.meshes.new_from_object(evaluated,preserve_all_data_layers=True,depsgraph=graph))
            copy=own(bpy.data.objects,bpy.data.objects.new(obj.name+'_Bake',mesh))
            scene.collection.objects.link(copy)
            copy.matrix_world=matrix
            uv=(mesh.uv_layers.get('JD_Surface') or mesh.uv_layers.active).name
            for index in range(len(mesh.materials)):
                if index not in targets:mesh.materials[index]=None
            nodes=[]
            for slot,(original,key,info) in targets.items():
                mat=own(bpy.data.materials,original.copy() if original else bpy.data.materials.new('JD_Default'))
                if not mat.node_tree:mat.use_nodes=True
                tree=mat.node_tree
                out=tree.get_output_node('CYCLES')
                bs=out.inputs['Surface'].links[0].from_node if out and out.inputs['Surface'].is_linked else None
                if not bs or bs.type!='BSDF_PRINCIPLED':
                    raise ValueError('Bake needs Principled BSDF connected to Surface: '+mat.name)
                if not original or not original.node_tree:
                    for name,value in [('Base Color',mat.diffuse_color),('Roughness',mat.roughness),('Metallic',mat.metallic)]:
                        bs.inputs[name].default_value=value
                for n in tree.nodes:n.select=False
                target=tree.nodes.new('ShaderNodeTexImage')
                emit=tree.nodes.new('ShaderNodeEmission')
                target.select=True
                tree.nodes.active=target
                if slot<len(mesh.materials):mesh.materials[slot]=mat
                else:mesh.materials.append(mat)
                info.update(glow=list(bs.inputs['Emission Color'].default_value[:3]),strength=bs.inputs['Emission Strength'].default_value)
                nodes.append((tree,out,bs,target,emit,key,info))
            layer=scene.view_layers[0]
            layer.objects.active=copy
            copy.select_set(True,view_layer=layer)
            with context.temp_override(scene=scene,view_layer=layer,active_object=copy,object=copy,selected_objects=[copy],selected_editable_objects=[copy]):
                for tag,name in [('normal',None),('color','Base Color'),('rough','Roughness'),('metal','Metallic')]:
                    if tag=='metal' and all(not row[2].inputs['Metallic'].is_linked for row in nodes):
                        for tree,out,bs,target,emit,key,info in nodes:
                            info['maps']['metal']=jd_constant_metal(folder,asset,size,bs.inputs['Metallic'].default_value)
                        advance(len(nodes),tag)
                        continue
                    with contextlib.ExitStack() as images:
                        for tree,out,bs,target,emit,key,info in nodes:
                            if name:
                                socket=bs.inputs[name]
                                color=emit.inputs['Color']
                                for link in list(color.links):tree.links.remove(link)
                                if socket.is_linked:
                                    source=socket.links[0].from_socket
                                    if name!='Base Color' and source.type!='VALUE':
                                        scalar=tree.nodes.new('ShaderNodeMath')
                                        scalar.operation='ADD'
                                        scalar.inputs[1].default_value=0
                                        tree.links.new(source,scalar.inputs[0])
                                        source=scalar.outputs[0]
                                    tree.links.new(source,color)
                                else:color.default_value=socket.default_value if name=='Base Color' else [socket.default_value]*3+[1]
                                tree.links.new(emit.outputs[0],out.inputs['Surface'])
                            im=bpy.data.images.new('JD_'+tag,size,size,alpha=False)
                            images.callback(bpy.data.images.remove,im,do_unlink=True)
                            im.colorspace_settings.name='sRGB' if tag=='color' else 'Non-Color'
                            target.image=im
                            tree.nodes.active=target
                        layer.update()
                        result=bpy.ops.object.bake(type='EMIT' if name else 'NORMAL',normal_space='TANGENT',uv_layer=uv,margin=min(16,size//16),use_clear=True)
                        if 'FINISHED' not in result:raise RuntimeError('Bake failed: '+obj.name+' '+tag)
                        for tree,out,bs,target,emit,key,info in nodes:
                            rel='tex/'+asset+'_'+key+'_'+tag+'.png'
                            im=target.image
                            im.file_format='PNG'
                            im.filepath_raw=str(folder/rel)
                            im.save()
                            info['maps'][tag]=rel
                        advance(len(nodes),tag)


    def jd_unpack_objects(objects):
        seen=set()
        def unpack_tree(tree):
            if not tree or tree in seen:return
            seen.add(tree)
            for node in tree.nodes:
                if node.type=='GROUP':unpack_tree(node.node_tree)
                if node.type=='TEX_IMAGE' and node.image and node.image.source=='FILE':jd_unpack(node.image)
        for obj in objects:
            for slot in obj.material_slots:
                if slot.material:unpack_tree(slot.material.node_tree)

    def jd_export(context,folder,asset,selection=False,bake_pbr=False,size=2048,objects=None,device='CPU',progress=lambda f,label:None,source=None,workers=1,procedural=True):
        from pxr import Usd,UsdGeom,Vt,Gf,Sdf
        import numpy as np
        scene=context.scene
        if objects is None:objects=jd_scene_objects(context,selection)
        if not objects:raise ValueError('No visible meshes')
        if bake_pbr:jd_unpack_objects(objects)
        graph=context.evaluated_depsgraph_get()
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
        if bake_pbr:(folder/'tex').mkdir()
        stage=Usd.Stage.CreateNew((folder/(asset+'_geometry.usdc')).as_posix())
        UsdGeom.SetStageUpAxis(stage,'Y');UsdGeom.SetStageMetersPerUnit(stage,1)
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage,'/Geometry').GetPrim())
        fps=scene.render.fps/scene.render.fps_base
        stage.SetFramesPerSecond(fps);stage.SetTimeCodesPerSecond(fps)
        meta=dict(bake_pbr=bake_pbr,asset=asset,frame=scene.frame_current,fps=fps,meshes=0,bindings=0,materials={},source=source or Path(bpy.data.filepath).name,device=device)
        paths={}
        def walk(col,p):
            for o in col.objects:paths.setdefault(o,p)
            for child in col.children:walk(child,p+'/C_'+jd_id(child.name))
        walk(scene.collection,'/Geometry')
        keys={};jobs=[];cache={};scopes={};slots_total=0
        images={}
        include_images=bool(procedural and not bake_pbr and (not isinstance(procedural,dict) or procedural.get('images',True)))
        meta['include_images']=include_images
        def material(m):
            if not bake_pbr and m in keys:return keys[m]
            key='M_'+jd_id(m.name if m else 'Default')
            if bake_pbr:key+='_'+str(len(meta['materials'])+1)
            while key in meta['materials']:key+='_1'
            info=dict(color=[.5]*3,rough=.5,metal=0,glow=[0]*3,strength=0,tint=None,normal=1,maps={})
            keys[m]=key;meta['materials'][key]=info
            if bake_pbr or not m:return key
            info.update(color=list(m.diffuse_color[:3]),rough=m.roughness,metal=m.metallic)
            if not m.node_tree:return key
            if procedural:
                jd_graph(m,info,(lambda im:jd_image(im,folder,asset,images)) if include_images else None)
                info['graph']['options']=procedural if isinstance(procedural,dict) else {}
                return key
            def src(socket):return socket.links[0].from_node if socket.is_linked else None
            output=next((n for n in m.node_tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output),None)
            bs=src(output.inputs['Surface']) if output else None
            if not bs or bs.type!='BSDF_PRINCIPLED':return key
            pin=bs.inputs
            info.update(color=list(pin['Base Color'].default_value[:3]),rough=pin['Roughness'].default_value,metal=pin['Metallic'].default_value,glow=list(pin['Emission Color'].default_value[:3]),strength=pin['Emission Strength'].default_value)
            return key
        def read(items,k,n,d=np.float32):
            arr=np.empty(len(items)*n,dtype=d);items.foreach_get(k,arr);return arr.reshape(-1,n)
        R=np.array([[1,0,0],[0,0,1],[0,-1,0]])
        for i,o in enumerate(objects):
            if i%10==0:progress(.02+.08*i/len(objects),f'Geometry {i+1}/{len(objects)}')
            ob=o.evaluated_get(graph);me=ob.data
            if not me.polygons:continue
            path=paths.get(o,'/Geometry')+'/O_'+jd_id(o.name)+'_'+str(i)
            mesh=UsdGeom.Mesh.Define(stage,path);prim=mesh.GetPrim()
            prim.SetDisplayName(o.name)
            M=np.array(ob.matrix_world)
            P=((read(me.vertices,'co',3)@M[:3,:3].T+M[:3,3])@R.T*scene.unit_settings.scale_length).astype('f')
            if not np.isfinite(P).all():raise ValueError('Invalid coordinates: '+o.name)
            mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(P));mesh.CreateExtentAttr([Gf.Vec3f(*P.min(0).tolist()),Gf.Vec3f(*P.max(0).tolist())])
            mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(read(me.polygons,'loop_total',1,np.int32).ravel()))
            mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(read(me.loops,'vertex_index',1,np.int32).ravel()))
            mesh.CreateSubdivisionSchemeAttr('none')
            if np.linalg.det(M[:3,:3])<0:mesh.CreateOrientationAttr('leftHanded')
            N=read(me.corner_normals,'vector',3)@np.linalg.inv(M[:3,:3])@R.T
            N/=np.maximum(np.linalg.norm(N,axis=1,keepdims=True),1e-10)
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(N.astype('f')));mesh.SetNormalsInterpolation('faceVarying')
            uv=me.uv_layers.get('JD_Surface') or me.uv_layers.active
            if include_images:uv=next((u for u in me.uv_layers if u.active_render),uv)
            if bake_pbr and not uv:raise ValueError('Missing UV: '+o.name)
            if uv:UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st',Sdf.ValueTypeNames.TexCoord2fArray,'faceVarying').Set(Vt.Vec2fArray.FromNumpy(read(uv.uv,'vector',2)))
            indices=read(me.polygons,'material_index',1,np.int32).ravel()
            groups={};targets={};fingerprint=None
            render_uv=next((u.name for u in me.uv_layers if u.active_render),None)
            for j in np.unique(indices):
                m=ob.material_slots[int(j)].material if j<len(ob.material_slots) else None
                original=m.original if m else None
                slots_total+=1
                if not bake_pbr:
                    key=material(m)
                    if include_images and not uv and any(x['type']=='TEX_IMAGE' for x in meta['materials'][key].get('graph',{}).get('nodes',{}).values()):
                        raise ValueError('Missing UV: '+o.name)
                else:
                    token=(original,uv.name,render_uv)
                    if token not in scopes:scopes[token]=jd_scope(original,uv.name,render_uv)
                    scope=scopes[token]
                    if scope=='tile':identity=('tile',original)
                    elif scope=='local':
                        # Identical evaluated surfaces in isolated bake scenes, translation independent.
                        if fingerprint is None:
                            digest=hashlib.sha256()
                            for array in (M[:3,:3],read(me.vertices,'co',3),read(me.loops,'vertex_index',1,np.int32),
                                          read(me.polygons,'loop_total',1,np.int32),read(me.corner_normals,'vector',3),
                                          read(uv.uv,'vector',2),indices):
                                digest.update(str(array.shape).encode())
                                digest.update(array.tobytes())
                            fingerprint=digest.digest()
                        identity=('local',token,fingerprint,int(j))
                    else:identity=('single',i,int(j))
                    if identity not in cache:
                        key=material(m)
                        cache[identity]=key
                        target=(original,key,meta['materials'][key])
                        if scope=='tile':jobs.append((o,{0:target},uv.name))
                        else:targets[int(j)]=target
                    key=cache[identity]
                groups.setdefault(key,[]).append(j)
            if targets:jobs.append((o,targets,None))
            coords={}
            for key in groups:
                for item in meta['materials'][key].get('graph',{}).get('nodes',{}).values():
                    if 'coord' in item:coords[item['coord']]=item.get('inverse')
            if coords:
                local=read(me.vertices,'co',3)
                for attr,inv in coords.items():
                    matrix=np.array(inv)@M if inv else np.eye(4)
                    values=(local@matrix[:3,:3].T+matrix[:3,3]).astype('f')
                    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(attr,Sdf.ValueTypeNames.Float3Array,'vertex').Set(Vt.Vec3fArray.FromNumpy(values))
            for key,slots in groups.items():
                sub=UsdGeom.Subset.Define(stage,path+'/JDMat_'+key)
                sub.CreateFamilyNameAttr('materialBind');sub.CreateElementTypeAttr('face')
                sub.CreateIndicesAttr(Vt.IntArray.FromNumpy(np.flatnonzero(np.isin(indices,slots)).astype('i')))
                meta['bindings']+=1
            UsdGeom.Subset.SetFamilyType(mesh,'materialBind','partition')
            meta['meshes']+=1
        if not meta['meshes']:raise ValueError('No polygon geometry')
        stage.GetRootLayer().Save()
        meta['slots']=slots_total
        done=0
        total=len(cache)*4
        def advance(count,tag):
            nonlocal done
            done+=count
            progress(.10+.74*done/max(1,total),f'Bake {done}/{total}  {tag}')
        if workers>1 and len(jobs)>=workers*2:
            # Partition whole surfaces, never split material slots of one mesh.
            groups=[[] for _ in range(workers)]
            loads=[0]*workers
            for job in sorted(jobs,key=lambda j:-len(j[1])):
                idx=loads.index(min(loads))
                groups[idx].append(job)
                loads[idx]+=len(job[1])
            def describe(job):
                obj,targets,tile=job
                return [obj.name,tile,[[slot,mat.name if mat else None,mat.library.filepath if mat and mat.library else None,key,info]
                                        for slot,(mat,key,info) in targets.items()]]
            put(folder.parent/'plan.json',dict(total=total,parts=[[describe(j) for j in part] for part in groups[1:]]))
            jobs=groups[0]
        if jobs:advance(0,'')
        for obj,targets,tile in jobs:
            jd_bake(context,obj,targets,folder,asset,size,tile,device,advance)
        meta['procedural']=bool(procedural and not bake_pbr)
        report={k:dict(nodes=len(v['graph']['nodes']),warnings=v['graph']['warnings']) for k,v in meta['materials'].items() if 'graph' in v}
        if isinstance(procedural,dict) and not procedural.get('report',True):report={}
        for key,row in report.items():
            if row['warnings']:print('JD PROCEDURAL',key,*row['warnings'],sep=' | ',flush=True)
        (folder/'procedural_report.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        (folder/'manifest.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
        return meta

    def jd_worker_script(folder):
        path=folder.parent/'jd_component_worker.py'
        path.write_text(JD_WORKER,encoding='utf8')
        return str(path.resolve())

    def jd_build(folder,hy):
        env=os.environ.copy()
        for k in ('PYTHONHOME','PYTHONPATH','PXR_PLUGINPATH_NAME'):env.pop(k,None)
        with open(folder/'build.log','w',encoding='utf8') as log:
            subprocess.run([str(hy),'-B',jd_worker_script(folder),str(folder.resolve())],env=env,cwd=folder,stdout=log,stderr=subprocess.STDOUT,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if not list(folder.glob('*_Component.hip*')):raise RuntimeError('HIP not created')

    def jd_version(value):
        match=re.fullmatch(r'[vV]?([0-9]{1,12})',value.strip())
        if not match:raise ValueError('Enter an export version such as v010 or 10')
        return f'v{int(match.group(1)):03d}'

    def jd_step(delta):
        def step(props,pressed):
            if pressed:
                try:n=int(jd_version(props.export_version)[1:])
                except ValueError:return
                props.export_version=f'v{max(0,min(999999999999,n+delta)):03d}'
        return step

    def jd_destination(source,version=None):
        file=Path(source)
        match=re.search(r'(?i)(?:^|[_.-])(v[0-9]+)$',file.stem)
        if not source:
            raise ValueError('Save the Blender file before exporting')
        work=next((p for p in file.parents if p.name.lower()=='work' and p.parent!=Path(p.anchor)),file.parent)
        return work/'export'/(jd_version(version) if version is not None else match.group(1).lower() if match and len(match.group(1))<=13 else 'v001')

    def jd_generate(context,folder,asset,selection,hy,bake_pbr=False,size=2048,cpu_only=False,procedural=True):
        import tempfile
        # Build in isolation. A failed cook must leave the last usable export intact.
        manifest=folder/'manifest.json'
        if folder.exists() and any(folder.iterdir()):
            previous=json.loads(manifest.read_text(encoding='utf8')) if manifest.is_file() else {}
            if previous.get('source')!=Path(bpy.data.filepath).name or previous.get('asset')!=asset:
                raise ValueError('Output already belongs to another asset or blend file')
        folder.parent.mkdir(parents=True,exist_ok=True)
        tmp=next((p/'agentAI'/'temp' for p in folder.parents if (p/'agentAI'/'temp').is_dir()),folder.parent)
        with tempfile.TemporaryDirectory(dir=tmp,prefix=time.strftime('%Y%m%d_jd_export_')) as tmpname:
            staging=Path(tmpname)/'build'
            try:
                jd_export(context,staging,asset,selection,bake_pbr,size,device=jd_gpu() if bake_pbr and not cpu_only else 'CPU',procedural=procedural)
                jd_build(staging,hy)
            except Exception as exc:
                if (staging/'build.log').exists():
                    log=folder.parent/(folder.name+'_failed.log')
                    shutil.copyfile(staging/'build.log',log)
                    if isinstance(exc,subprocess.CalledProcessError):
                        raise RuntimeError(jd_reason(log,f'Houdini exited ({exc.returncode})')) from exc
                raise
            jd_publish(staging,folder,tmpname)

    def jd_publish(staging,folder,tmpname):
        if not folder.exists():
            staging.rename(folder)
            return
        # Only replace generated files. Retain any other files in this directory.
        changes=[]
        try:
            for item in sorted(staging.rglob('*')):
                if not item.is_file():continue
                rel=item.relative_to(staging)
                dst=folder/rel
                if not dst.resolve().is_relative_to(folder.resolve()):raise ValueError(str(dst))
                dst.parent.mkdir(exist_ok=True,parents=True)
                backup=None
                if dst.exists():
                    backup=Path(tmpname)/'old'/rel
                    backup.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copy2(dst,backup)
                    if dst.suffix in ('.hip','.hiplc','.hipnc'):
                        shutil.copy2(dst,dst.with_suffix(dst.suffix+'.bak'))
                os.replace(item,dst)
                changes.append((dst,backup))
        except Exception:
            for dst,backup in reversed(changes):
                if backup:os.replace(backup,dst)
                else:dst.unlink(missing_ok=True)
            raise

    def jd_houdini_installs():
        import hashlib
        found={}
        def add(path,hint=''):
            if not path:return
            exe=Path(os.path.expandvars(str(path).strip('"')))
            if not exe.is_absolute():return
            if exe.is_dir():exe=exe/'bin'/'hython.exe'
            if exe.name.lower() not in ('hython.exe','hython') or not exe.is_file():return
            exe=exe.resolve()
            match=re.search(r'(?i)houdini[ _-]*(\d+(?:\.\d+){1,3})',exe.parent.parent.name)
            label=match.group(1) if match else hint
            if re.fullmatch(r'\d+\.\d+\.0\.\d+',label):
                label='.'.join(label.split('.')[:2]+label.split('.')[-1:])
            if exe not in found or label:found[exe]=label
            return exe
        preferred=add(os.environ.get('JD_HYTHON'))
        add(os.environ.get('HFS'))
        if os.name=='nt':
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive,r'SOFTWARE\Side Effects Software\Houdini') as key:
                        for i in range(winreg.QueryInfoKey(key)[1]):
                            version,path,_=winreg.EnumValue(key,i)
                            if re.fullmatch(r'\d+(?:\.\d+){1,3}',version) and isinstance(path,str):add(path,version)
                except OSError:pass
            root=Path(os.environ.get('ProgramW6432') or os.environ.get('ProgramFiles','C:/Program Files'))/'Side Effects Software'
            for exe in root.glob('Houdini*/bin/hython.exe'):add(exe)
        items=[]
        paths={}
        for exe,label in sorted(found.items(),key=lambda pair:tuple(map(int,pair[1].split('.'))) if pair[1] else (),reverse=True):
            ident='H_'+hashlib.sha256(str(exe).encode()).hexdigest()[:16]
            title='Houdini '+(label or exe.parent.parent.name)
            if list(found.values()).count(label)>1:title+='  ('+str(exe.parent.parent)+')'
            items.append((ident,title,str(exe)))
            paths[ident]=exe
            if exe==preferred:default=ident
        if not items:items=[('NONE','No Houdini installation found','Install Houdini or configure JD_HYTHON and restart Blender')]
        return items,paths,default if preferred else items[0][0]

    JD_HOU_ITEMS,JD_HOU_PATHS,JD_HOU_DEFAULT=jd_houdini_installs()


    # GUI jobs run Blender and Hython sequentially in private processes.
    # No background thread accesses RNA. Only publish a validated, finished job.
    JD_JOB=None
    JD_NOTE=''
    JD_BOOT="""import importlib.util,sys;from pathlib import Path;root=Path(sys.argv[-1]);spec=importlib.util.spec_from_file_location('jd_worker',root/'worker.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);mod.jd_child(root)"""

    def jd_capacity(size,limit):
        if limit<=1 or os.name!='nt':return 1
        try:
            import ctypes
            mem=(ctypes.c_ulonglong*8)()
            mem[0]=64
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):return 1
            free=min(mem[2],mem[4])/(1024**3)
            tool=Path(os.environ['SystemRoot'])/'System32'/'nvidia-smi.exe'
            data=subprocess.check_output([str(tool),'--query-gpu=name,memory.free','--format=csv,noheader,nounits'],
                creationflags=subprocess.CREATE_NO_WINDOW,timeout=4,text=True)
            vram=next(int(line.rsplit(',',1)[1]) for line in data.splitlines() if '5090' in line)/1024
            return max(1,min(limit or 2,1+int((free-10)//10),int((vram-5)//(12 if size>2048 else 7))))
        except Exception:return 1

    def jd_child(root):
        args=json.loads((root/'args.json').read_text(encoding='utf8'))
        scene=bpy.data.scenes[args['scene']]
        layer=scene.view_layers[args['layer']]
        objects=[layer.objects[n] for n in args['objects']]
        device=jd_gpu() if args['bake'] and not args.get('cpu_only') else 'CPU'
        rank=int(sys.argv[-2]) if sys.argv[-2].isdigit() else 0
        def progress(f,label):
            put(root/(f'status{rank}.json' if rank else 'status.json'),dict(f=f,label=label,device=device),best_effort=True)
        progress(.02,'Loading scene')
        with bpy.context.temp_override(scene=scene,view_layer=layer):
            scene.frame_set(args['frame'],subframe=args['subframe'])
            if rank:
                if device=='CPU':raise RuntimeError('Secondary GPU unavailable')
                plan=json.loads((root/'plan.json').read_text('utf8'))
                materials={(m.name,m.library.filepath if m.library else None):m for m in bpy.data.materials}
                results={}
                done=0
                def advance(count,tag):
                    nonlocal done
                    done+=count
                    progress(.1+.74*done/plan['total'],f'Bake {done} {tag}')
                for obj,tile,rows in plan['parts'][rank-1]:
                    targets={}
                    for slot,name,library,key,info in rows:
                        targets[slot]=(materials[name,library] if name else None,key,info)
                        results[key]=info
                    jd_bake(bpy.context,layer.objects[obj],targets,root/'build',args['asset'],args['size'],tile,device,advance)
                put(root/f'result{rank}.json',results)
                return
            count=jd_capacity(args['size'],args.get('workers',0)) if device!='CPU' else 1
            jd_export(bpy.context,root/'build',args['asset'],False,args['bake'],args['size'],objects,device,progress,args['source'],count,args.get('procedural',True))
            if (root/'plan.json').exists():return
        progress(.85,'Textures ready' if args['bake'] else 'Materials ready')

    def jd_open(folder,hy):
        app=hy.with_name('houdini.exe' if os.name=='nt' else 'houdini')
        hip=next(p for p in folder.glob('*_Component.hip*') if p.suffix!='.bak')
        subprocess.Popen([str(app),str(hip)],cwd=folder)

    def jd_check(folder,asset,source):
        manifest=folder/'manifest.json'
        if folder.exists() and any(folder.iterdir()):
            previous=json.loads(manifest.read_text(encoding='utf8')) if manifest.is_file() else {}
            if previous.get('source')!=source or previous.get('asset')!=asset:
                raise ValueError('Output already belongs to another asset or blend file')

    class JD_Run:
        def __init__(self,folder,asset,hy,open_hip):
            import tempfile
            self.source=Path(bpy.data.filepath).name
            self.folder,self.asset,self.hy,self.open_hip=folder,asset,hy,open_hip
            jd_check(folder,asset,self.source)
            folder.parent.mkdir(parents=True,exist_ok=True)
            self.root=Path(tempfile.mkdtemp(prefix='jd_job_',dir=folder.parent))
            self.stage=self.root/'build'
            self.process=None
            self.device=''
            self.label='Preparing snapshot'
            self.f=.01
            self.cancelled=False
            self.phase='Blender'
            self.helpers=[]
            self.retry_gpu=False
            self.recovered=False
            self.offsets={}
        def start(self,context,selection,bake,size,workers=0,cpu_only=False,procedural=True):
            objects=jd_scene_objects(context,selection)
            if not objects:raise ValueError('No visible meshes')
            if bake:jd_unpack_objects(objects)
            args=dict(objects=[o.name for o in objects],scene=context.scene.name,layer=context.view_layer.name,
                      frame=context.scene.frame_current,subframe=context.scene.frame_subframe,source=self.source,
                      asset=self.asset,bake=bake,size=size,workers=workers,cpu_only=cpu_only,procedural=procedural)
            self.retry_gpu=bake and not cpu_only
            put(self.root/'args.json',args)
            shutil.copyfile(__file__,self.root/'worker.py')
            snapshot=self.root/'scene.blend'
            result=bpy.ops.wm.save_as_mainfile(filepath=str(snapshot),copy=True,relative_remap=True,compress=False,check_existing=False)
            if 'FINISHED' not in result:raise RuntimeError('Cannot create export snapshot')
            self.cmd=[bpy.app.binary_path,'-b','--factory-startup','--disable-autoexec',str(snapshot),'--python-exit-code','1','--python-expr',JD_BOOT,'--',str(self.root)]
            self.launch(self.cmd,self.root/'blender.log')
        def launch(self,cmd,log,env=None):
            self.log=log
            with log.open('wb') as stream:
                self.process=subprocess.Popen(cmd,cwd=log.parent,env=env,stdout=stream,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def parallel(self):
            if not self.helpers:
                self.plan=json.loads((self.root/'plan.json').read_text('utf8'))
                for rank in range(1,len(self.plan['parts'])+1):
                    cmd=self.cmd[:-1]+[str(rank),self.cmd[-1]]
                    log=self.root/f'bake{rank}.log'
                    with log.open('wb') as stream:
                        self.helpers.append(subprocess.Popen(cmd,cwd=self.root,stdout=stream,stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
            done=0
            running=False
            for i,p in enumerate([self.process]+self.helpers):
                rc=p.poll()
                if rc:
                    if i:self.log=self.root/f'bake{i}.log'
                    raise RuntimeError(f'Bake worker {i+1} failed')
                running |= rc is None
                try:
                    st=json.loads((self.root/(f'status{i}.json' if i else 'status.json')).read_text('utf8'))
                    self.device=st['device']
                    if st['label'].startswith('Bake '):done+=int(st['label'].split()[1].split('/')[0])
                except (OSError,ValueError):pass
            total=self.plan['total']
            self.f=.10+.74*done/total
            self.label=f'Bake {done}/{total}  x{len(self.helpers)+1}'
            if running:return True
            path=self.stage/'manifest.json'
            meta=json.loads(path.read_text('utf8'))
            for rank in range(1,len(self.helpers)+1):
                part=json.loads((self.root/f'result{rank}.json').read_text('utf8'))
                for key,info in part.items():
                    if meta['materials'][key]['maps']:raise RuntimeError('Duplicate bake key')
                    meta['materials'][key]=info
            for info in meta['materials'].values():
                if set(info['maps'])!={'color','rough','normal','metal'} or any(not (self.stage/file).stat().st_size for file in info['maps'].values()):
                    raise RuntimeError('Incomplete bake')
            put(path,meta)
            return False
        def cancel(self):
            for p in self.helpers:
                if p.poll() is None:p.terminate()
            self.cancelled=True
            self.label='Cancelling...'
            if self.process and self.process.poll() is None:self.process.terminate()
        def gpu_fault(self):
            for path in [self.root/'blender.log']+[self.root/f'bake{i+1}.log' for i in range(len(self.helpers))]:
                with path.open('rb') as stream:
                    stream.seek(self.offsets.get(path,0))
                    while True:
                        pos=stream.tell()
                        line=stream.readline()
                        if not line:break
                        if b'cycles' in line and b'ERROR' in line and any(k in line.lower() for k in
                                (b'cuda',b'optix',b'gpu memory',b'illegal address',b'cucontext',b'cuctx')):
                            self.log=path
                            return True
                        if not line.endswith(b'\n'):
                            stream.seek(pos)
                            break
                    self.offsets[path]=stream.tell()
            return False
        def retry_cpu(self):
            self.retry_gpu=False
            for p in self.helpers+[self.process]:
                if p.poll() is None:p.terminate()
            for p in self.helpers+[self.process]:p.wait()
            self.helpers=[]
            args=json.loads((self.root/'args.json').read_text('utf8'))
            args.update(cpu_only=True,workers=1)
            put(self.root/'args.json',args)
            for name in ('plan.json','status.json'):
                (self.root/name).unlink(missing_ok=True)
            if self.stage.exists():self.stage.rename(self.root/'rejected_gpu')
            self.device,self.label,self.f='CPU','GPU failed - restarting bake on CPU',.01
            self.recovered=True
            self.launch(self.cmd,self.root/'cpu.log')
        def poll(self):
            try:
                if self.phase=='Blender' and self.retry_gpu and not self.cancelled and self.gpu_fault():
                    return self.retry_cpu()
                return self.poll_step()
            except Exception:
                if self.phase=='Blender' and self.retry_gpu and not self.cancelled and self.gpu_fault():
                    return self.retry_cpu()
                raise
        def poll_step(self):
            if self.phase=='Blender' and not self.cancelled and (self.root/'plan.json').exists():
                if self.parallel():return
            code=self.process.poll()
            if code==0 and self.phase=='Blender' and not self.cancelled and not self.helpers and (self.root/'plan.json').exists():
                if self.parallel():return
            if code is None:
                if self.phase=='Blender' and not self.cancelled:
                    try:
                        status=json.loads((self.root/'status.json').read_text(encoding='utf8'))
                        self.f,self.label,self.device=status['f'],status['label'],status['device']
                    except (OSError,ValueError):pass
                elif self.phase=='Houdini' and not self.cancelled:
                    try:
                        with self.log.open('rb') as stream:
                            stream.seek(max(0,stream.seek(0,2)-8192))
                            tail=stream.read()
                        steps=re.findall(rb'JD_PROGRESS (\d+) (\d+)',tail)
                        if b'JD_SAVE' in tail:self.f,self.label=.99,'Saving HIP and USD'
                        elif b'JD_COOK' in tail:self.f,self.label=.97,'Cooking component'
                        elif steps:
                            done,total=map(int,steps[-1])
                            self.f,self.label=.85+.11*done/total,f'Houdini materials {done}/{total}'
                    except OSError:pass
                return
            if self.cancelled:return 'Export cancelled'
            if code:raise RuntimeError(f'{self.phase} failed (exit {code})')
            if self.phase=='Blender':
                for logfile in [self.log]+[self.root/f'bake{i+1}.log' for i in range(len(self.helpers))]:
                    with logfile.open('rb') as stream:
                        if any(b'cycles' in line and b'ERROR' in line for line in stream):
                            self.log=logfile
                            raise RuntimeError('Cycles bake failed. Check the first Cycles error')
                if not (self.stage/'manifest.json').is_file():raise RuntimeError('Missing export manifest')
                self.phase='Houdini'
                self.label='Starting Houdini'
                self.f=.85
                env=os.environ.copy()
                for k in ('PYTHONHOME','PYTHONPATH','PXR_PLUGINPATH_NAME'):env.pop(k,None)
                self.launch([str(self.hy),'-B',jd_worker_script(self.stage),str(self.stage.resolve())],self.stage/'build.log',env)
                return
            if not list(self.stage.glob('*_Component.hip*')) or not (self.stage/'component'/(self.asset+'.usd')).is_file():
                raise RuntimeError('Component is incomplete')
            jd_check(self.folder,self.asset,self.source)
            jd_publish(self.stage,self.folder,self.root)
            self.log=self.folder/'build.log'
            if self.open_hip:jd_open(self.folder,self.hy)
            return 'Complete: '+self.folder.name+' / '+self.asset+(' (CPU retry)' if self.recovered else '')
        def cleanup(self):
            for p in self.helpers+[self.process]:
                if p and p.poll() is None:
                    p.terminate()
                    p.wait()
            shutil.rmtree(self.root,ignore_errors=True)

    def jd_reason(path,fallback):
        try:
            with path.open('rb') as stream:
                stream.seek(max(0,stream.seek(0,2)-131072))
                lines=stream.read().decode('utf8','replace').splitlines()
        except OSError:return fallback
        for line in reversed(lines):
            if re.match(r'^[\w.]+(?:Error|Exception|Failure|Fault|Failed):\s*\S',line):
                return line.strip()
        for line in lines:
            if 'script failed, expr:' not in line and re.search(r'(?i)\b(error|fatal|exception|out of memory|access violation)\b',line):
                if not line.startswith((' ','\t')):return line.strip()
        return fallback

    def jd_hint(reason,phase):
        for pattern,hint in (
            ('missing uv','Chọn mesh trên → Edit Mode → A → U → Unwrap. Kiểm tra UV Map đang active rồi xuất lại.'),
            ('no visible meshes','Bật hiển thị và render cho mesh. Chọn mesh hoặc tắt Selected meshes only.'),
            ('no polygon|invalid coordinates|singular matrix','Kiểm tra mặt, modifier và các trục Scale bằng 0 trên mesh.'),
            ('principled','Nối Principled BSDF vào Surface của Material Output đang dùng.'),
            ('unsupported map','Dùng Image Texture trực tiếp hoặc bật Bake PBR textures cho shader phức tạp.'),
            ('texture conflict','Đổi tên ảnh trùng hoặc chọn đường dẫn texture khác.'),
            ('external image|packed texture','Lưu ảnh ra đĩa rồi dùng File → External Data → Find Missing Files để liên kết lại.'),
            ('permission|access is denied|winerror 32','Đóng file đích đang bị khóa và kiểm tra quyền ghi thư mục export.'),
            ('no space|disk full','Giải phóng dung lượng ổ chứa thư mục export và thư mục tạm.'),
            ('out of memory|cuda|optix|cycles|bake|gpu','Giảm kích thước bake, thử CPU Only và kiểm tra material cùng UV.'),
            ('another asset|jsondecode','Chọn version xuất trống hoặc kiểm tra source và asset trong manifest.json.'),
            ('another export','Chờ tác vụ hiện tại kết thúc hoặc bấm Cancel Export.'),
            ('save the blender|snapshot','Lưu file .blend và kiểm tra quyền ghi thư mục export.'),
            ('export version','Nhập số phiên bản, ví dụ v002.'),
            ('license','Kiểm tra giấy phép Houdini và renderer trên máy.'),
            ('redshift|unknown operator','Kiểm tra Redshift có nạp được trong bản Houdini đã chọn.'),
            ('houdini unavailable|hython','Chọn bản Houdini có hython.exe rồi khởi động lại Blender.'),
            ('filenotfound|no such file','Kiểm tra đường dẫn được báo và khôi phục file còn thiếu.'),
        ):
            if re.search(pattern,reason,re.I):return hint
        if phase=='Houdini':return 'Kiểm tra node báo lỗi trong log và bản Houdini đã chọn có nạp Redshift.'
        return 'Thử xuất riêng từng mesh bằng Selected meshes only để khoanh vùng lỗi. Nếu vẫn lỗi, gửi chi tiết bên trên kèm log nếu có.'

    def jd_error_box(layout,note,width):
        import textwrap
        box=layout.box()
        for index,part in enumerate(note.splitlines()):
            for line in textwrap.wrap(part,width):
                row=box.row()
                row.alert=index==0
                row.label(text=line)

    def jd_notify(exc,phase='Export',log=None):
        global JD_NOTE
        reason=str(exc).strip() or type(exc).__name__
        if log and re.match(r'(Blender failed|Houdini failed|Bake worker|Cycles bake failed)',reason):
            reason=jd_reason(log,reason)
        detail=' '.join(reason.split())
        JD_NOTE=f'Lỗi {phase} — {detail[:600]}\nCách xử lý — {jd_hint(detail,phase)}'
        if log:JD_NOTE+='\nLog — '+str(log)
        if not bpy.app.background:
            note=JD_NOTE
            def draw(menu,context):
                jd_error_box(menu.layout,note,64)
            try:bpy.context.window_manager.popup_menu(draw,title='JD BlenderBridge',icon='ERROR')
            except Exception:traceback.print_exc()
        return JD_NOTE

    def jd_poll():
        global JD_JOB,JD_NOTE
        job=JD_JOB
        if not job:return
        try:note=job.poll()
        except Exception as error:
            traceback.print_exc()
            source=getattr(job,'log',None)
            log=None
            try:
                if source:
                    dest=job.folder.parent/(job.folder.name+'_failed.log')
                    shutil.copyfile(source,dest)
                    log=dest
            except OSError:pass
            note=jd_notify(error,job.phase,log or source)
        if note:
            JD_JOB=None
            JD_NOTE=note
            job.cleanup()
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()
        return .25 if JD_JOB else None

    def jd_stop_job():
        global JD_JOB
        if JD_JOB:
            JD_JOB.cancel()
            if JD_JOB.process:JD_JOB.process.wait()
            JD_JOB.cleanup()
            JD_JOB=None
        if bpy.app.timers.is_registered(jd_poll):bpy.app.timers.unregister(jd_poll)

    class JD_OT_cancel(bpy.types.Operator):
        bl_idname='wm.jd_cancel_export'
        bl_label='Cancel Export'
        def execute(self,context):
            if JD_JOB:JD_JOB.cancel()
            return {'FINISHED'}

    def jd_draw(layout):
        if JD_JOB:
            layout.label(text=JD_JOB.label)
            if JD_JOB.device:layout.label(text=JD_JOB.device)
            layout.progress(factor=JD_JOB.f,type='BAR',text=f'{JD_JOB.f:.0%}')
            layout.operator('wm.jd_cancel_export',icon='CANCEL')
        else:
            if JD_NOTE.startswith('Lỗi '):
                width=bpy.context.region.width/bpy.context.preferences.system.ui_scale
                jd_error_box(layout,JD_NOTE,max(12,int((width-52)/8)))
            elif JD_NOTE:layout.label(text=JD_NOTE)
            layout.operator('wm.jd_component',icon='EXPORT')


    class JD_OT_component(bpy.types.Operator):
        bl_idname='wm.jd_component'
        bl_label='Export USD + Houdini Component'
        asset:bpy.props.StringProperty(name='Asset',default='Asset')
        houdini_version:bpy.props.EnumProperty(name='Houdini',items=JD_HOU_ITEMS,default=JD_HOU_DEFAULT)
        hython:bpy.props.StringProperty(name='Hython',options={'HIDDEN','SKIP_SAVE'})
        selection:bpy.props.BoolProperty(name='Selected meshes only',default=False)
        bake_pbr:bpy.props.BoolProperty(name='Bake PBR textures',default=False,description='Bake Base Color, Roughness, Metallic and tangent Normal per mesh and material slot. Use non-overlapping UVs in 0-1')
        cpu_only:bpy.props.BoolProperty(name='CPU only',default=False,description='Bake without GPU acceleration')
        bake_workers:bpy.props.IntProperty(name='GPU workers',default=0,min=0,max=3,description='0 Auto (serial), 1 serial, 2 or 3 parallel. Limited by available RAM and VRAM on RTX 5090')
        bake_size:bpy.props.EnumProperty(name='Bake resolution',items=[(str(n),str(n)+' px','') for n in (256,512,1024,2048,4096)],default='2048')
        open_hip:bpy.props.BoolProperty(name='Open HIP in new Houdini session',default=False)
        export_version:bpy.props.StringProperty(name='Export version',options={'SKIP_SAVE'},description='Output folder only, e.g. v010')
        version_down:bpy.props.BoolProperty(name='Previous version',options={'SKIP_SAVE'},get=lambda p:False,set=jd_step(-1))
        version_up:bpy.props.BoolProperty(name='Next version',options={'SKIP_SAVE'},get=lambda p:False,set=jd_step(1))
        def invoke(self,context,event):
            try:self.export_version=jd_version(jd_destination(bpy.data.filepath).name)
            except ValueError as e:
                self.report({'ERROR'},jd_notify(e))
                return {'CANCELLED'}
            self.asset=jd_id(Path(bpy.data.filepath).stem.split('_model')[0])
            self.hython=''
            return context.window_manager.invoke_props_dialog(self,width=540)
        def draw(self,context):
            box=self.layout.box()
            row=box.row(align=True)
            row.label(text='Export version')
            row.scale_y=1.15
            try:
                folder=jd_destination(bpy.data.filepath,self.export_version)
                n=int(folder.name[1:])
            except ValueError:
                folder=None
                n=0
            left=row.row(align=True)
            left.enabled=n>0
            left.prop(self,'version_down',text='',icon='REMOVE',toggle=True)
            row.prop(self,'export_version',text='')
            right=row.row(align=True)
            right.enabled=folder is not None and n<999999999999
            right.prop(self,'version_up',text='',icon='ADD',toggle=True)
            if folder is None:
                box.label(text='Enter a version such as v010 or 10',icon='ERROR')
                return
            box.label(text=str(folder),icon='FILE_FOLDER')
            if (folder/'manifest.json').exists():
                self.layout.label(text='Re-export replaces USD, textures and HIP in this version.',icon='INFO')
            self.layout.prop(self,'asset')
            self.layout.prop(self,'houdini_version')
            if not JD_HOU_PATHS:
                self.layout.label(text='Install Houdini or set JD_HYTHON and restart Blender.',icon='ERROR')
            self.layout.prop(self,'selection')
            self.layout.prop(self,'bake_pbr')
            if self.bake_pbr:
                self.layout.prop(self,'bake_size')
                self.layout.prop(self,'cpu_only')
                if not self.cpu_only:self.layout.prop(self,'bake_workers')
                self.layout.label(text='Use non-overlapping UVs in 0-1 per material.',icon='INFO')
            self.layout.prop(self,'open_hip')
        def execute(self,context):
            try:
                hy=Path(bpy.path.abspath(self.hython)) if self.hython else JD_HOU_PATHS.get(self.houdini_version)
                if not hy or not hy.is_file() or hy.name.lower() not in ('hython.exe','hython'):raise ValueError('Houdini unavailable. Check installation and restart Blender.')
                folder=jd_destination(bpy.data.filepath,self.export_version if self.properties.is_property_set('export_version') else None)
                asset=jd_id(self.asset)
                if asset[0].isdigit():asset='A_'+asset
                global JD_JOB,JD_NOTE
                if JD_JOB:raise ValueError('Another export is running')
                if not bpy.app.background:
                    job=JD_Run(folder,asset,hy,self.open_hip)
                    try:
                        job.start(context,self.selection,self.bake_pbr,int(self.bake_size),self.bake_workers,self.cpu_only,not self.bake_pbr)
                        bpy.app.timers.register(jd_poll,first_interval=.1,persistent=True)
                    except Exception:
                        job.cancel()
                        if job.process:job.process.wait()
                        job.cleanup()
                        raise
                    JD_JOB=job
                    JD_NOTE=''
                    return {'FINISHED'}
                jd_generate(context,folder,asset,self.selection,hy,self.bake_pbr,int(self.bake_size),self.cpu_only,not self.bake_pbr)
                if self.open_hip:jd_open(folder,hy)
                self.report({'INFO'},'USD + HIP: '+str(folder))
                return {'FINISHED'}
            except Exception as exc:
                self.report({'ERROR'},jd_notify(exc))
                return {'CANCELLED'}






    class JD_OT_bridge(bpy.types.Operator):
        bl_idname="wm.jd_bridge"
        bl_label="JD BlenderBridge - Start / Stop"
        def execute(self,context):
            if KEY:stop()
            else:start()
            self.report({"INFO"},"JD Bridge "+("ON" if KEY else "OFF"))
            return {"FINISHED"}
    def menu_entry(self,context):
        self.layout.separator()
        self.layout.operator("wm.jd_bridge",text="JD BlenderBridge - Start / Stop",icon="LINKED" if KEY else "UNLINKED")

    class JD_PT_bridge(bpy.types.Panel):
        bl_label="JD BlenderBridge"
        bl_idname="JD_PT_bridge"
        bl_space_type="VIEW_3D"
        bl_region_type="UI"
        bl_category="JD"
        def draw(self,context):
            self.layout.label(text=("ON" if KEY else "OFF")+"  |  PID "+str(PID))
            self.layout.operator("wm.jd_bridge",text="Stop Bridge" if KEY else "Start Bridge")

            self.layout.separator()
            jd_draw(self.layout)

    def add_ui():
        bpy.utils.register_class(JD_OT_cancel)
        bpy.utils.register_class(JD_OT_component)
        bpy.utils.register_class(JD_PT_bridge)
        bpy.types.VIEW3D_MT_view.append(menu_entry)

    def register():
        bpy.utils.register_class(JD_OT_bridge)
        add_ui()

    def unregister():
        stop()
        bpy.types.VIEW3D_MT_view.remove(menu_entry)
        bpy.utils.unregister_class(JD_PT_bridge)
        jd_stop_job()
        bpy.utils.unregister_class(JD_OT_cancel)
        bpy.utils.unregister_class(JD_OT_component)
        bpy.utils.unregister_class(JD_OT_bridge)
else:
    parser=argparse.ArgumentParser()
    parser.add_argument("op",choices=["inspect","run","capture"])
    parser.add_argument("file",nargs="?")
    parser.add_argument("--pid",required=True,type=int)
    parser.add_argument("--blend",default="")
    parser.add_argument("--scene",default="")
    parser.add_argument("--edit",action="store_true")
    parser.add_argument("--timeout",type=float,default=12)
    a=parser.parse_args()
    root=BASE/str(a.pid)
    key=bytes.fromhex(json.loads((root/"session.json").read_text())["key"])
    ident=secrets.token_hex(16)
    q=dict(id=ident,pid=a.pid,op=a.op,blend=a.blend,scene=a.scene,edit=a.edit,time=time.time())
    if a.op=="run":
        f=Path(a.file).resolve(strict=True)
        if f.suffix!=".py":parser.error("Expected .py")
        data=f.read_bytes()
        target=root/"scripts"/(ident+".py")
        target.write_bytes(data)
        q.update(file=str(target),sha256=hashlib.sha256(data).hexdigest())
    q["mac"]=sign(key,q)
    put(root/(ident+".request"),q)
    reply=root/(ident+".reply")
    end=time.monotonic()+a.timeout
    while not reply.exists():
        if time.monotonic()>end:sys.exit("Timeout. Inspect before retrying. ID "+ident)
        time.sleep(.08)
    ans=json.loads(reply.read_text(encoding="utf8"))
    reply.unlink()
    if a.op=="run":target.unlink(missing_ok=True)
    print(json.dumps(ans,ensure_ascii=True))
    sys.exit(0 if ans["ok"] else 1)


