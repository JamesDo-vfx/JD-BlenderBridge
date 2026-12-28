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



