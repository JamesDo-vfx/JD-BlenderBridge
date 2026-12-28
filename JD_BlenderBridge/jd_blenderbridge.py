"""JD Blender Bridge. Local per-user file transport. No network dependencies."""
bl_info = {"name":"JD BlenderBridge","blender":(5, 3, 0),"version":(1, 1, 12),"category":"System"}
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
    JD_WORKER = '"""Standalone Hython worker for JD BlenderBridge. Run only in a new process."""\nimport hou, json, sys, os, voptoolutils\nfrom pathlib import Path\nfrom pxr import Usd,UsdGeom,UsdShade,Sdf\n\ndef check(stage,meta):\n    assert stage and stage.GetDefaultPrim(), "No defaultPrim"\n    counts=dict(proxy=0,mesh=0,bindings=0,materials=0,textures=0)\n    for p in stage.Traverse():\n        if p.GetPath().HasPrefix(\'/\'+stage.GetDefaultPrim().GetName()+\'/geo/proxy\'):\n            if p.IsA(UsdGeom.Mesh):\n                assert UsdGeom.Imageable(p).ComputePurpose()==\'proxy\'\n                counts[\'proxy\']+=1\n            continue\n        if p.IsA(UsdGeom.Mesh):\n            assert UsdGeom.Imageable(p).ComputePurpose()==\'render\',str(p.GetPath())\n            counts[\'mesh\']+=1\n            assert UsdGeom.PrimvarsAPI(p).GetPrimvar(\'st\').HasValue(),str(p.GetPath())\n        if p.GetName().startswith(\'JDMat_\'):\n            mat=UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]\n            assert mat and mat.GetPrim().GetName()==p.GetName()[6:],str(p.GetPath())\n            counts[\'bindings\']+=1\n        if p.IsA(UsdShade.Material):\n            for context in [\'mtlx\',\'Redshift\']:\n                assert UsdShade.Material(p).ComputeSurfaceSource(context)[0],str(p.GetPath())+context\n            counts[\'materials\']+=1\n        if p.IsA(UsdShade.Shader):\n            for a in p.GetAttributes():\n                if a.GetTypeName()==Sdf.ValueTypeNames.Asset:\n                    v=a.Get()\n                    if v and v.path:\n                        assert v.resolvedPath or Path(v.path).is_file(),v.path\n                        counts[\'textures\']+=1\n    print(\'JD CHECK\',counts,flush=True)\n    assert counts[\'proxy\']>0 and counts[\'mesh\']==meta[\'meshes\'] and counts[\'bindings\']==meta[\'bindings\']\n    assert counts[\'materials\']==len(meta[\'materials\'])\n    assert counts[\'textures\']>=2*sum(len(m[\'maps\']) for m in meta[\'materials\'].values())\n    return counts\n\ndef build(folder):\n    meta=json.loads((folder/\'manifest.json\').read_text(encoding=\'utf8\'))\n    name=meta[\'asset\']\n    assert not hou.isUIAvailable() and not hou.node(\'/stage\').children()\n    if \'redshift::StandardMaterial\' not in hou.vopNodeTypeCategory().nodeTypes():\n        raise RuntimeError(\'Redshift plugin missing for \'+hou.applicationVersionString())\n    hou.setFps(meta[\'fps\'])\n    hou.setFrame(meta[\'frame\'])\n    ext={\'Commercial\':\'hip\',\'Indie\':\'hiplc\',\'Apprentice\':\'hipnc\'}.get(str(hou.licenseCategory()).split(\'.\')[-1])\n    if not ext:raise RuntimeError(str(hou.licenseCategory()))\n    hip=folder/(name+\'_Component.\'+ext)\n    if hip.exists():raise FileExistsError(hip)\n    hou.hipFile.setName(hip.as_posix())\n    s=hou.node(\'/stage\')\n    g=s.createNode(\'componentgeometry\',\'JD_Geometry\')\n    g.setParms({\'sourceinput\':0,\'partitionattribs\':\'materialBind\',\'prefixpartitionsubsets\':0})\n    geo=g.node(\'sopnet/geo\')\n    source=geo.createNode(\'usdimport\',\'LOAD_\'+name)\n    source.setParms({\'filepath1\':\'$HIP/\'+name+\'_geometry.usdc\',\'primpattern\':\'/Geometry/**/O_*\'})\n    render=source.createOutputNode(\'unpackusd::2.0\',\'RENDER_full_resolution\')\n    render.setParms({\'output\':1,\'addnameattrib\':0,\'addfilepathattrib\':0})\n    proxy=render.createOutputNode(\'polyreduce::2.0\',\'PROXY_PolyReduce_30pct\')\n    proxy.setParms({\'target\':0,\'percentage\':30.0})\n    geo.node(\'default\').setInput(0,render)\n    fallback=geo.createNode(\'switch\',\'Keep_original_if_proxy_empty\')\n    fallback.setInput(0,proxy)\n    fallback.setInput(1,render)\n    fallback.parm(\'input\').setExpression(\'nprims("../PROXY_PolyReduce_30pct") == 0\',hou.exprLanguage.Hscript)\n    geo.node(\'proxy\').setInput(0,fallback)\n    geo.layoutChildren()\n    lib=s.createNode(\'materiallibrary\',\'JD_Materials\')\n    lib.bypass(True)\n    lib.parm(\'materials\').set(0)\n    library={\'matpathprefix\':\'/ASSET/mtl/\'}\n    bindings={}\n    assign=s.createNode(\'componentmaterial\',\'JD_Bindings\')\n\n    assign.parm(\'nummaterials\').set(len(meta[\'materials\']))\n    for i,(key,m) in enumerate(meta[\'materials\'].items(),1):\n        if i==1 or i%5==0 or i==len(meta[\'materials\']):\n            print(\'JD_PROGRESS\',i,len(meta[\'materials\']),flush=True)\n        karma=voptoolutils._setupMtlXBuilderSubnet(destination_node=lib,name=key+\'_Karma\',\n            mask=voptoolutils.KARMAMTLX_TAB_MASK,folder_label=\'Karma Material Builder\',render_context=\'kma\')\n        red=lib.createNode(\'rs_usd_material_builder\',key+\'_Redshift\')\n        for builder in (karma,red):builder.setMaterialFlag(False)\n        members=[karma,red]\n        def node(t,label):\n            owner=red if t.startswith(\'redshift::\') else karma\n            return owner.createNode(t,label)\n        k=next(n for n in karma.children() if n.type().name()==\'mtlxstandard_surface\')\n        r=node(\'redshift::StandardMaterial\',\'RS\')\n        out=next(n for n in red.children() if n.type().name()==\'redshift_usd_material\')\n        default=out.input(0)\n        out.setInput(0,r)\n        if default and not default.outputs():default.destroy()\n        for o,rough,metal,em in [(k,\'specular_roughness\',\'metalness\',\'emission\'),(r,\'refl_roughness\',\'metalness\',\'emission_weight\')]:\n            o.parmTuple(\'base_color\').set(m[\'color\'])\n            o.parmTuple(\'emission_color\').set(m[\'glow\'])\n            o.setParms({rough:m[\'rough\'],metal:m[\'metal\'],em:m[\'strength\']})\n        for tag,file in m[\'maps\'].items():\n            path=\'$HIP/\'+file\n            kt=node(\'mtlximage\',\'MX_\'+tag)\n            kt.setParms({\'signature\':{\'color\':\'color3\',\'rough\':\'default\',\'metal\':\'default\',\'normal\':\'vector3\'}[tag],\'file\':path,\'filecolorspace\':\'srgb_texture\' if tag==\'color\' else \'Raw\'})\n            rt=node(\'redshift::TextureSampler\',\'RS_\'+tag)\n            rt.setParms({\'tex0\':path,\'tex0_colorSpace\':\'sRGB\' if tag==\'color\' else \'Raw\'})\n            if tag==\'normal\':\n                kn=node(\'mtlxnormalmap\',\'MX_NormalMap\');kn.setInput(0,kt);kn.parm(\'scale\').set(m[\'normal\'])\n                rn=node(\'redshift::BumpMap\',\'RS_NormalMap\');rn.setParms({\'inputType\':\'1\',\'scale\':m[\'normal\']});rn.setNamedInput(\'input\',rt,0)\n                k.setNamedInput(\'normal\',kn,0);r.setNamedInput(\'bump_input\',rn,0)\n            elif tag==\'metal\':\n                k.setNamedInput(\'metalness\',kt,0);r.setNamedInput(\'metalness\',rt,0)\n            elif tag==\'rough\':\n                k.setNamedInput(\'specular_roughness\',kt,0);r.setNamedInput(\'refl_roughness\',rt,0)\n            else:\n                if m[\'tint\']:\n                    km=node(\'mtlxmultiply\',\'MX_Tint\');km.parm(\'signature\').set(\'color3\');km.setInput(0,kt);km.parmTuple(\'in2_color3\').set(m[\'tint\'])\n                    rm=node(\'redshift::RSMathMulVector\',\'RS_Tint\');rm.setInput(0,rt);rm.parmTuple(\'input2\').set(m[\'tint\']);kt,rt=km,rm\n                k.setNamedInput(\'base_color\',kt,0);r.setNamedInput(\'base_color\',rt,0)\n        for builder in members:builder.layoutChildren()\n        c=lib.createNode(\'collect\',key);c.setInput(0,karma,0);c.setInput(1,red,0);c.setMaterialFlag(True)\n        library.update({\'matnode\'+str(i):c.name(),\'matpath\'+str(i):\'/ASSET/mtl/\'+key})\n        bindings.update({\'primpattern\'+str(i):\'/ASSET/geo/**/JDMat_\'+key,\'matspecpath\'+str(i):\'/ASSET/mtl/\'+key})\n        x,y=((i-1)%2)*16,-((i-1)//2)*7\n        karma.setPosition(hou.Vector2(x,y));red.setPosition(hou.Vector2(x+6,y))\n        c.setPosition(hou.Vector2(x+3,y-2.5))\n        box=lib.createNetworkBox();box.setComment(key+\' | Karma + Redshift\')\n        for o in members+[c]:box.addItem(o)\n        box.fitAroundContents()\n    print(\'JD_BIND\',flush=True)\n    lib.parm(\'materials\').set(len(meta[\'materials\']))\n    lib.setParms(library)\n    assign.setParms(bindings)\n    lib.bypass(False)\n    assign.setInput(0,g);assign.setInput(1,lib)\n    end=s.createNode(\'componentoutput\',name);end.setInput(0,assign)\n    end.parm(\'lopoutput\').set(\'$HIP/component/\'+name+\'.usd\')\n    for layer in (\'geo\',\'mtl\',\'payload\',\'extra\'):\n        end.parm(layer+\'layer\').set(name+\'_\'+layer+\'.usdc\')\n    end.parm(\'localize\').set(0)\n    end.setDisplayFlag(True);s.layoutChildren()\n    print(\'JD_COOK\',flush=True)\n    stage=end.stage()\n    for o in [g,lib,assign,end]:\n        print(o.name(),o.errors(),o.warnings(),flush=True)\n        if o.errors():raise RuntimeError(o.errors())\n    check(stage,meta)\n    del stage\n    print(\'JD_SAVE\',flush=True)\n    hou.hipFile.save(hip.as_posix())\n    end.parm(\'execute\').pressButton()\n    if end.errors():raise RuntimeError(end.errors())\n    result=folder/\'component\'/(name+\'.usd\')\n    usd=Usd.Stage.Open(result.as_posix())\n    assert UsdGeom.GetStageUpAxis(usd)==\'Y\' and UsdGeom.GetStageMetersPerUnit(usd)==1\n    check(usd,meta)\n    print(\'JD COMPLETE\',hip,result)\n\nif __name__==\'__main__\':build(Path(sys.argv[1]).resolve())\n'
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

    def jd_export(context,folder,asset,selection=False,bake_pbr=False,size=2048,objects=None,device='CPU',progress=lambda f,label:None,source=None,workers=1):
        from pxr import Usd,UsdGeom,Vt,Gf,Sdf
        import numpy as np
        scene=context.scene
        if objects is None:objects=jd_scene_objects(context,selection)
        if not objects:raise ValueError('No visible meshes')
        jd_unpack_objects(objects)
        graph=context.evaluated_depsgraph_get()
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
        (folder/'tex').mkdir()
        stage=Usd.Stage.CreateNew((folder/(asset+'_geometry.usdc')).as_posix())
        UsdGeom.SetStageUpAxis(stage,'Y');UsdGeom.SetStageMetersPerUnit(stage,1)
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage,'/Geometry').GetPrim())
        fps=scene.render.fps/scene.render.fps_base
        stage.SetFramesPerSecond(fps);stage.SetTimeCodesPerSecond(fps)
        meta=dict(asset=asset,frame=scene.frame_current,fps=fps,meshes=0,bindings=0,materials={},source=source or Path(bpy.data.filepath).name,device=device)
        paths={}
        def walk(col,p):
            for o in col.objects:paths.setdefault(o,p)
            for child in col.children:walk(child,p+'/C_'+jd_id(child.name))
        walk(scene.collection,'/Geometry')
        keys={};used={};jobs=[];cache={};scopes={};slots_total=0
        def material(m):
            if not bake_pbr and m in keys:return keys[m]
            key='M_'+jd_id(m.name if m else 'Default')
            if bake_pbr:key+='_'+str(len(meta['materials'])+1)
            while key in meta['materials']:key+='_1'
            info=dict(color=[.5]*3,rough=.5,metal=0,glow=[0]*3,strength=0,tint=None,normal=1,maps={})
            keys[m]=key;meta['materials'][key]=info
            if bake_pbr or not m:return key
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
                f=jd_unpack(im) or Path(bpy.path.abspath(im.filepath,library=im.library)).resolve()
                if im.source!='FILE' or not f.is_file():raise ValueError('Need external image: '+im.name)
                if f not in used:
                    dest=folder/'tex'/(asset+'_'+str(len(used)+1).zfill(3)+'_'+jd_id(f.stem)+f.suffix)
                    shutil.copyfile(f,dest);used[f]=dest.relative_to(folder).as_posix()
                info['maps'][tag]=used[f]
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
            groups={};targets={};fingerprint=None
            render_uv=next((u.name for u in me.uv_layers if u.active_render),None)
            for j in np.unique(indices):
                m=ob.material_slots[int(j)].material if j<len(ob.material_slots) else None
                original=m.original if m else None
                slots_total+=1
                if not bake_pbr:key=material(m)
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
        if not source:
            raise ValueError('Save the Blender file before exporting')
        work=next((p for p in file.parents if p.name.lower()=='work' and p.parent!=Path(p.anchor)),file.parent)
        return work/'export'/(jd_version(version) if version is not None else match.group(1).lower() if match and len(match.group(1))<=13 else 'v001')

    def jd_generate(context,folder,asset,selection,hy,bake_pbr=False,size=2048,cpu_only=False):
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
                jd_export(context,staging,asset,selection,bake_pbr,size,device=jd_gpu() if bake_pbr and not cpu_only else 'CPU')
                jd_build(staging,hy)
            except Exception:
                if (staging/'build.log').exists():
                    shutil.copyfile(staging/'build.log',folder.parent/(folder.name+'_failed.log'))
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
            jd_export(bpy.context,root/'build',args['asset'],False,args['bake'],args['size'],objects,device,progress,args['source'],count)
            if (root/'plan.json').exists():return
        progress(.85,'Textures ready')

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
        def start(self,context,selection,bake,size,workers=0,cpu_only=False):
            objects=jd_scene_objects(context,selection)
            if not objects:raise ValueError('No visible meshes')
            jd_unpack_objects(objects)
            args=dict(objects=[o.name for o in objects],scene=context.scene.name,layer=context.view_layer.name,
                      frame=context.scene.frame_current,subframe=context.scene.frame_subframe,source=self.source,
                      asset=self.asset,bake=bake,size=size,workers=workers,cpu_only=cpu_only)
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
            if code:raise RuntimeError(self.phase+' failed')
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
                self.launch([str(self.hy),'-B','-c',JD_WORKER,str(self.stage)],self.stage/'build.log',env)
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

    def jd_poll():
        global JD_JOB,JD_NOTE
        job=JD_JOB
        if not job:return
        try:note=job.poll()
        except Exception as error:
            traceback.print_exc()
            note=str(error)
            try:
                log=job.folder.parent/(job.folder.name+'_failed.log')
                shutil.copyfile(job.log,log)
                note+=' - see '+log.name
            except OSError:pass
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
            if JD_NOTE:layout.label(text=JD_NOTE)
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
                        job.start(context,self.selection,self.bake_pbr,int(self.bake_size),self.bake_workers,self.cpu_only)
                        bpy.app.timers.register(jd_poll,first_interval=.1,persistent=True)
                    except Exception:
                        job.cancel()
                        if job.process:job.process.wait()
                        job.cleanup()
                        raise
                    JD_JOB=job
                    JD_NOTE=''
                    return {'FINISHED'}
                jd_generate(context,folder,asset,self.selection,hy,self.bake_pbr,int(self.bake_size),self.cpu_only)
                if self.open_hip:jd_open(folder,hy)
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


