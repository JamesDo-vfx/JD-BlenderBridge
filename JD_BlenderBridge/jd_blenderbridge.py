"""JD Blender Bridge. Local per-user file transport. No network dependencies."""
bl_info = {"name":"JD BlenderBridge","blender":(5, 3, 0),"version":(1, 1, 6),"category":"System"}
import os, sys, time, json, secrets, hashlib, hmac, io, contextlib, traceback, argparse
from pathlib import Path

BASE = Path(os.environ["LOCALAPPDATA"]) / "JD_BlenderBridge"
PID = os.getpid()
ROOT = BASE / str(PID)
KEY = None
SEQ = 0
def put(path, data):
    tmp = path.with_suffix(".tmp-" + secrets.token_hex(8))
    tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    os.replace(tmp,path)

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
    JD_WORKER = '"""Standalone Hython worker for JD BlenderBridge. Run only in a new process."""\nimport hou, json, sys, os, voptoolutils\nfrom pathlib import Path\nfrom pxr import Usd,UsdGeom,UsdShade,Sdf\n\ndef check(stage,meta):\n    assert stage and stage.GetDefaultPrim(), "No defaultPrim"\n    counts=dict(proxy=0,mesh=0,bindings=0,materials=0,textures=0)\n    for p in stage.Traverse():\n        if p.GetPath().HasPrefix(\'/\'+stage.GetDefaultPrim().GetName()+\'/geo/proxy\'):\n            if p.IsA(UsdGeom.Mesh):\n                assert UsdGeom.Imageable(p).ComputePurpose()==\'proxy\'\n                counts[\'proxy\']+=1\n            continue\n        if p.IsA(UsdGeom.Mesh):\n            assert UsdGeom.Imageable(p).ComputePurpose()==\'render\',str(p.GetPath())\n            counts[\'mesh\']+=1\n            assert UsdGeom.PrimvarsAPI(p).GetPrimvar(\'st\').HasValue(),str(p.GetPath())\n        if p.GetName().startswith(\'JDMat_\'):\n            mat=UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]\n            assert mat and mat.GetPrim().GetName()==p.GetName()[6:],str(p.GetPath())\n            counts[\'bindings\']+=1\n        if p.IsA(UsdShade.Material):\n            for context in [\'mtlx\',\'Redshift\']:\n                assert UsdShade.Material(p).ComputeSurfaceSource(context)[0],str(p.GetPath())+context\n            counts[\'materials\']+=1\n        if p.IsA(UsdShade.Shader):\n            for a in p.GetAttributes():\n                if a.GetTypeName()==Sdf.ValueTypeNames.Asset:\n                    v=a.Get()\n                    if v and v.path:\n                        assert v.resolvedPath or Path(v.path).is_file(),v.path\n                        counts[\'textures\']+=1\n    print(\'JD CHECK\',counts,flush=True)\n    assert counts[\'proxy\']>0 and counts[\'mesh\']==meta[\'meshes\'] and counts[\'bindings\']==meta[\'bindings\']\n    assert counts[\'materials\']==len(meta[\'materials\'])\n    assert counts[\'textures\']>=2*sum(len(m[\'maps\']) for m in meta[\'materials\'].values())\n    return counts\n\ndef build(folder):\n    meta=json.loads((folder/\'manifest.json\').read_text(encoding=\'utf8\'))\n    name=meta[\'asset\']\n    assert not hou.isUIAvailable() and not hou.node(\'/stage\').children()\n    if \'redshift::StandardMaterial\' not in hou.vopNodeTypeCategory().nodeTypes():\n        raise RuntimeError(\'Redshift plugin missing for \'+hou.applicationVersionString())\n    hou.setFps(meta[\'fps\'])\n    hou.setFrame(meta[\'frame\'])\n    ext={\'Commercial\':\'hip\',\'Indie\':\'hiplc\',\'Apprentice\':\'hipnc\'}.get(str(hou.licenseCategory()).split(\'.\')[-1])\n    if not ext:raise RuntimeError(str(hou.licenseCategory()))\n    hip=folder/(name+\'_Component.\'+ext)\n    if hip.exists():raise FileExistsError(hip)\n    hou.hipFile.setName(hip.as_posix())\n    s=hou.node(\'/stage\')\n    g=s.createNode(\'componentgeometry\',\'JD_Geometry\')\n    g.setParms({\'sourceinput\':0,\'partitionattribs\':\'materialBind\',\'prefixpartitionsubsets\':0})\n    geo=g.node(\'sopnet/geo\')\n    source=geo.createNode(\'usdimport\',\'LOAD_\'+name)\n    source.setParms({\'filepath1\':\'$HIP/\'+name+\'_geometry.usdc\',\'primpattern\':\'/Geometry/**/O_*\'})\n    render=source.createOutputNode(\'unpackusd::2.0\',\'RENDER_full_resolution\')\n    render.setParms({\'output\':1,\'addnameattrib\':0,\'addfilepathattrib\':0})\n    proxy=render.createOutputNode(\'polyreduce::2.0\',\'PROXY_PolyReduce_30pct\')\n    proxy.setParms({\'target\':0,\'percentage\':30.0})\n    geo.node(\'default\').setInput(0,render)\n    geo.node(\'proxy\').setInput(0,proxy)\n    geo.layoutChildren()\n    lib=s.createNode(\'materiallibrary\',\'JD_Materials\')\n    lib.setParms({\'matpathprefix\':\'/ASSET/mtl/\',\'materials\':len(meta[\'materials\'])})\n    assign=s.createNode(\'componentmaterial\',\'JD_Bindings\')\n    assign.setInput(0,g);assign.setInput(1,lib)\n    assign.parm(\'nummaterials\').set(len(meta[\'materials\']))\n    for i,(key,m) in enumerate(meta[\'materials\'].items(),1):\n        karma=voptoolutils._setupMtlXBuilderSubnet(destination_node=lib,name=key+\'_Karma\',\n            mask=voptoolutils.KARMAMTLX_TAB_MASK,folder_label=\'Karma Material Builder\',render_context=\'kma\')\n        red=lib.createNode(\'rs_usd_material_builder\',key+\'_Redshift\')\n        for builder in (karma,red):builder.setMaterialFlag(False)\n        members=[karma,red]\n        def node(t,label):\n            owner=red if t.startswith(\'redshift::\') else karma\n            return owner.createNode(t,label)\n        k=next(n for n in karma.children() if n.type().name()==\'mtlxstandard_surface\')\n        r=node(\'redshift::StandardMaterial\',\'RS\')\n        out=next(n for n in red.children() if n.type().name()==\'redshift_usd_material\')\n        default=out.input(0)\n        out.setInput(0,r)\n        if default and not default.outputs():default.destroy()\n        for o,rough,metal,em in [(k,\'specular_roughness\',\'metalness\',\'emission\'),(r,\'refl_roughness\',\'metalness\',\'emission_weight\')]:\n            o.parmTuple(\'base_color\').set(m[\'color\'])\n            o.parmTuple(\'emission_color\').set(m[\'glow\'])\n            o.setParms({rough:m[\'rough\'],metal:m[\'metal\'],em:m[\'strength\']})\n        for tag,file in m[\'maps\'].items():\n            path=\'$HIP/\'+file\n            kt=node(\'mtlximage\',\'MX_\'+tag)\n            kt.setParms({\'signature\':{\'color\':\'color3\',\'rough\':\'default\',\'normal\':\'vector3\'}[tag],\'file\':path,\'filecolorspace\':\'srgb_texture\' if tag==\'color\' else \'Raw\'})\n            rt=node(\'redshift::TextureSampler\',\'RS_\'+tag)\n            rt.setParms({\'tex0\':path,\'tex0_colorSpace\':\'sRGB\' if tag==\'color\' else \'Raw\'})\n            if tag==\'normal\':\n                kn=node(\'mtlxnormalmap\',\'MX_NormalMap\');kn.setInput(0,kt);kn.parm(\'scale\').set(m[\'normal\'])\n                rn=node(\'redshift::BumpMap\',\'RS_NormalMap\');rn.setParms({\'inputType\':\'1\',\'scale\':m[\'normal\']});rn.setNamedInput(\'input\',rt,0)\n                k.setNamedInput(\'normal\',kn,0);r.setNamedInput(\'bump_input\',rn,0)\n            elif tag==\'rough\':\n                k.setNamedInput(\'specular_roughness\',kt,0);r.setNamedInput(\'refl_roughness\',rt,0)\n            else:\n                if m[\'tint\']:\n                    km=node(\'mtlxmultiply\',\'MX_Tint\');km.parm(\'signature\').set(\'color3\');km.setInput(0,kt);km.parmTuple(\'in2_color3\').set(m[\'tint\'])\n                    rm=node(\'redshift::RSMathMulVector\',\'RS_Tint\');rm.setInput(0,rt);rm.parmTuple(\'input2\').set(m[\'tint\']);kt,rt=km,rm\n                k.setNamedInput(\'base_color\',kt,0);r.setNamedInput(\'base_color\',rt,0)\n        for builder in members:builder.layoutChildren()\n        c=lib.createNode(\'collect\',key);c.setInput(0,karma,0);c.setInput(1,red,0);c.setMaterialFlag(True)\n        lib.setParms({\'matnode\'+str(i):c.name(),\'matpath\'+str(i):\'/ASSET/mtl/\'+key})\n        assign.setParms({\'primpattern\'+str(i):\'/ASSET/geo/**/JDMat_\'+key,\'matspecpath\'+str(i):\'/ASSET/mtl/\'+key})\n        x,y=((i-1)%2)*16,-((i-1)//2)*7\n        karma.setPosition(hou.Vector2(x,y));red.setPosition(hou.Vector2(x+6,y))\n        c.setPosition(hou.Vector2(x+3,y-2.5))\n        box=lib.createNetworkBox();box.setComment(key+\' | Karma + Redshift\')\n        for o in members+[c]:box.addItem(o)\n        box.fitAroundContents()\n    end=s.createNode(\'componentoutput\',name);end.setInput(0,assign)\n    end.parm(\'lopoutput\').set(\'$HIP/component/\'+name+\'.usd\')\n    for layer in (\'geo\',\'mtl\',\'payload\',\'extra\'):\n        end.parm(layer+\'layer\').set(name+\'_\'+layer+\'.usdc\')\n    end.parm(\'localize\').set(0)\n    end.setDisplayFlag(True);s.layoutChildren()\n    stage=end.stage()\n    for o in [g,lib,assign,end]:\n        print(o.name(),o.errors(),o.warnings(),flush=True)\n        if o.errors():raise RuntimeError(o.errors())\n    check(stage,meta)\n    del stage\n    hou.hipFile.save(hip.as_posix())\n    end.parm(\'execute\').pressButton()\n    if end.errors():raise RuntimeError(end.errors())\n    result=folder/\'component\'/(name+\'.usd\')\n    usd=Usd.Stage.Open(result.as_posix())\n    assert UsdGeom.GetStageUpAxis(usd)==\'Y\' and UsdGeom.GetStageMetersPerUnit(usd)==1\n    check(usd,meta)\n    print(\'JD COMPLETE\',hip,result)\n\nif __name__==\'__main__\':build(Path(sys.argv[1]).resolve())\n'
    import bpy,shutil,subprocess,re
    def jd_id(n):
        return re.sub('[^A-Za-z0-9_]+','_',n).strip('_') or 'Item'

    def jd_export(context,folder,asset,selection=False):
        from pxr import Usd,UsdGeom,Vt,Gf,Sdf
        import numpy as np
        scene=context.scene
        graph=context.evaluated_depsgraph_get()
        objects=[o for o in (context.selected_objects if selection else context.view_layer.objects) if o.type=='MESH' and not o.hide_render and o.visible_get()]
        if not objects:raise ValueError('No visible meshes')
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
        (folder/'tex').mkdir()
        stage=Usd.Stage.CreateNew((folder/(asset+'_geometry.usdc')).as_posix())
        UsdGeom.SetStageUpAxis(stage,'Y');UsdGeom.SetStageMetersPerUnit(stage,1)
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage,'/Geometry').GetPrim())
        fps=scene.render.fps/scene.render.fps_base
        stage.SetFramesPerSecond(fps);stage.SetTimeCodesPerSecond(fps)
        meta=dict(asset=asset,frame=scene.frame_current,fps=fps,meshes=0,bindings=0,materials={},source=Path(bpy.data.filepath).name)
        paths={}
        def walk(col,p):
            for o in col.objects:paths.setdefault(o,p)
            for child in col.children:walk(child,p+'/C_'+jd_id(child.name))
        walk(scene.collection,'/Geometry')
        keys={};used={}
        def material(m):
            if m in keys:return keys[m]
            key='M_'+jd_id(m.name if m else 'Default')
            while key in meta['materials']:key+='_1'
            info=dict(color=[.5]*3,rough=.5,metal=0,glow=[0]*3,strength=0,tint=None,normal=1,maps={})
            keys[m]=key;meta['materials'][key]=info
            if not m:return key
            if not m.node_tree:
                info.update(color=list(m.diffuse_color[:3]),rough=m.roughness,metal=m.metallic);return key
            def src(socket):return socket.links[0].from_node if socket.is_linked else None
            output=next((n for n in m.node_tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output),None)
            bs=src(output.inputs['Surface']) if output else None
            if not bs or bs.type!='BSDF_PRINCIPLED':raise ValueError('Expected Principled BSDF: '+m.name)
            pin=bs.inputs
            info.update(color=list(pin['Base Color'].default_value[:3]),rough=pin['Roughness'].default_value,metal=pin['Metallic'].default_value,glow=list(pin['Emission Color'].default_value[:3]),strength=pin['Emission Strength'].default_value)
            for tag,slot in [('color','Base Color'),('rough','Roughness'),('normal','Normal')]:
                n=src(pin[slot])
                if not n:continue
                if n.type=='MIX_RGB' and n.blend_type=='MULTIPLY' and n.inputs[0].default_value==1:
                    info['tint']=list(n.inputs[2].default_value[:3]);n=src(n.inputs[1])
                if n and n.type=='NORMAL_MAP':
                    info['normal']=n.inputs['Strength'].default_value;n=src(n.inputs['Color'])
                if not n or n.type!='TEX_IMAGE' or not n.image:raise ValueError('Unsupported map: '+m.name+' '+slot)
                im=n.image
                f=Path(bpy.path.abspath(im.filepath,library=im.library)).resolve()
                if im.source!='FILE' or im.packed_file or not f.is_file():raise ValueError('Need external image: '+im.name)
                if f not in used:
                    dest=folder/'tex'/(asset+'_'+str(len(used)+1).zfill(3)+'_'+jd_id(f.stem)+f.suffix)
                    shutil.copyfile(f,dest);used[f]=dest.relative_to(folder).as_posix()
                info['maps'][tag]=used[f]
            return key
        def read(items,k,n,d=np.float32):
            arr=np.empty(len(items)*n,dtype=d);items.foreach_get(k,arr);return arr.reshape(-1,n)
        R=np.array([[1,0,0],[0,0,1],[0,-1,0]])
        for i,o in enumerate(objects):
            ob=o.evaluated_get(graph);me=ob.data
            if not me.polygons:continue
            path=paths.get(o,'/Geometry')+'/O_'+jd_id(o.name)+'_'+str(i)
            mesh=UsdGeom.Mesh.Define(stage,path);prim=mesh.GetPrim()
            prim.SetDisplayName(o.name)
            M=np.array(ob.matrix_world)
            P=((read(me.vertices,'co',3)@M[:3,:3].T+M[:3,3])@R.T*scene.unit_settings.scale_length).astype('f')
            if not np.isfinite(P).all():raise ValueError(o.name)
            mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(P));mesh.CreateExtentAttr([Gf.Vec3f(*P.min(0).tolist()),Gf.Vec3f(*P.max(0).tolist())])
            mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(read(me.polygons,'loop_total',1,np.int32).ravel()))
            mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(read(me.loops,'vertex_index',1,np.int32).ravel()))
            mesh.CreateSubdivisionSchemeAttr('none')
            if np.linalg.det(M[:3,:3])<0:mesh.CreateOrientationAttr('leftHanded')
            N=read(me.corner_normals,'vector',3)@np.linalg.inv(M[:3,:3])@R.T
            N/=np.maximum(np.linalg.norm(N,axis=1,keepdims=True),1e-10)
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(N.astype('f')));mesh.SetNormalsInterpolation('faceVarying')
            uv=me.uv_layers.get('JD_Surface') or me.uv_layers.active
            if not uv:raise ValueError('Missing UV: '+o.name)
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st',Sdf.ValueTypeNames.TexCoord2fArray,'faceVarying').Set(Vt.Vec2fArray.FromNumpy(read(uv.uv,'vector',2)))
            indices=read(me.polygons,'material_index',1,np.int32).ravel()
            groups={}
            for j in np.unique(indices):
                m=ob.material_slots[int(j)].material if j<len(ob.material_slots) else None
                groups.setdefault(material(m),[]).append(j)
            for key,slots in groups.items():
                sub=UsdGeom.Subset.Define(stage,path+'/JDMat_'+key)
                sub.CreateFamilyNameAttr('materialBind');sub.CreateElementTypeAttr('face')
                sub.CreateIndicesAttr(Vt.IntArray.FromNumpy(np.flatnonzero(np.isin(indices,slots)).astype('i')))
                meta['bindings']+=1
            UsdGeom.Subset.SetFamilyType(mesh,'materialBind','partition')
            meta['meshes']+=1
        if not meta['meshes']:raise ValueError('No polygon geometry')
        stage.GetRootLayer().Save()
        (folder/'manifest.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
        return meta

    def jd_build(folder,hy):
        env=os.environ.copy()
        for k in ('PYTHONHOME','PYTHONPATH','PXR_PLUGINPATH_NAME'):env.pop(k,None)
        with open(folder/'build.log','w',encoding='utf8') as log:
            subprocess.run([str(hy),'-B','-c',JD_WORKER,str(folder)],env=env,cwd=folder,stdout=log,stderr=subprocess.STDOUT,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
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
        if not source or not match or file.suffix.lower()!='.blend':
            raise ValueError('Save the Blender file with a version suffix, e.g. Asset_model_v009.blend')
        work=next((p for p in file.parents if p.name.lower()=='work' and p.parent!=Path(p.anchor)),file.parent)
        return work/'export'/(jd_version(version) if version is not None else match.group(1).lower())

    def jd_generate(context,folder,asset,selection,hy):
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
                jd_export(context,staging,asset,selection)
                jd_build(staging,hy)
            except Exception:
                if (staging/'build.log').exists():
                    shutil.copyfile(staging/'build.log',folder.parent/(folder.name+'_failed.log'))
                raise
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


    class JD_OT_component(bpy.types.Operator):
        bl_idname='wm.jd_component'
        bl_label='Export USD + Houdini Component'
        asset:bpy.props.StringProperty(name='Asset',default='Asset')
        houdini_version:bpy.props.EnumProperty(name='Houdini',items=JD_HOU_ITEMS,default=JD_HOU_DEFAULT)
        hython:bpy.props.StringProperty(name='Hython',options={'HIDDEN','SKIP_SAVE'})
        selection:bpy.props.BoolProperty(name='Selected meshes only',default=False)
        open_hip:bpy.props.BoolProperty(name='Open HIP in new Houdini session',default=False)
        export_version:bpy.props.StringProperty(name='Export version',options={'SKIP_SAVE'},description='Output folder only, e.g. v010')
        version_down:bpy.props.BoolProperty(name='Previous version',options={'SKIP_SAVE'},get=lambda p:False,set=jd_step(-1))
        version_up:bpy.props.BoolProperty(name='Next version',options={'SKIP_SAVE'},get=lambda p:False,set=jd_step(1))
        def invoke(self,context,event):
            try:self.export_version=jd_version(jd_destination(bpy.data.filepath).name)
            except ValueError as e:
                self.report({'ERROR'},str(e))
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
            for k in ('selection','open_hip'):self.layout.prop(self,k)
        def execute(self,context):
            try:
                hy=Path(bpy.path.abspath(self.hython)) if self.hython else JD_HOU_PATHS.get(self.houdini_version)
                if not hy or not hy.is_file() or hy.name.lower() not in ('hython.exe','hython'):raise ValueError('Houdini unavailable. Check installation and restart Blender.')
                folder=jd_destination(bpy.data.filepath,self.export_version if self.properties.is_property_set('export_version') else None)
                asset=jd_id(self.asset)
                if asset[0].isdigit():asset='A_'+asset
                jd_generate(context,folder,asset,self.selection,hy)
                if self.open_hip:
                    app=hy.with_name('houdini.exe' if os.name=='nt' else 'houdini')
                    hip=next(p for p in folder.glob('*_Component.hip*') if p.suffix!='.bak')
                    subprocess.Popen([str(app),str(hip)],cwd=folder)
                self.report({'INFO'},'USD + HIP: '+str(folder))
                return {'FINISHED'}
            except Exception as exc:
                self.report({'ERROR'},str(exc)[:150]+' | '+str(locals().get('folder','')))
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
            self.layout.operator("wm.jd_component",icon="EXPORT")

    def add_ui():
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


