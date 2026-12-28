"""Standalone Hython worker for JD BlenderBridge. Run only in a new process."""
import hou, json, sys, os, voptoolutils
from pathlib import Path
from pxr import Usd,UsdGeom,UsdShade,Sdf

def check(stage,meta):
    assert stage and stage.GetDefaultPrim(), "No defaultPrim"
    counts=dict(proxy=0,mesh=0,bindings=0,materials=0,textures=0)
    for p in stage.Traverse():
        if p.GetPath().HasPrefix('/'+stage.GetDefaultPrim().GetName()+'/geo/proxy'):
            if p.IsA(UsdGeom.Mesh):
                assert UsdGeom.Imageable(p).ComputePurpose()=='proxy'
                counts['proxy']+=1
            continue
        if p.IsA(UsdGeom.Mesh):
            assert UsdGeom.Imageable(p).ComputePurpose()=='render',str(p.GetPath())
            counts['mesh']+=1
            assert UsdGeom.PrimvarsAPI(p).GetPrimvar('st').HasValue(),str(p.GetPath())
        if p.GetName().startswith('JDMat_'):
            mat=UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]
            assert mat and mat.GetPrim().GetName()==p.GetName()[6:],str(p.GetPath())
            counts['bindings']+=1
        if p.IsA(UsdShade.Material):
            for context in ['mtlx','Redshift']:
                assert UsdShade.Material(p).ComputeSurfaceSource(context)[0],str(p.GetPath())+context
            counts['materials']+=1
        if p.IsA(UsdShade.Shader):
            for a in p.GetAttributes():
                if a.GetTypeName()==Sdf.ValueTypeNames.Asset:
                    v=a.Get()
                    if v and v.path:
                        assert v.resolvedPath or Path(v.path).is_file(),v.path
                        counts['textures']+=1
    print('JD CHECK',counts,flush=True)
    assert counts['proxy']>0 and counts['mesh']==meta['meshes'] and counts['bindings']==meta['bindings']
    assert counts['materials']==len(meta['materials'])
    assert counts['textures']>=2*sum(len(m['maps']) for m in meta['materials'].values())
    return counts

def build(folder):
    meta=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
    name=meta['asset']
    assert not hou.isUIAvailable() and not hou.node('/stage').children()
    if 'redshift::StandardMaterial' not in hou.vopNodeTypeCategory().nodeTypes():
        raise RuntimeError('Redshift plugin missing for '+hou.applicationVersionString())
    hou.setFps(meta['fps'])
    hou.setFrame(meta['frame'])
    ext={'Commercial':'hip','Indie':'hiplc','Apprentice':'hipnc'}.get(str(hou.licenseCategory()).split('.')[-1])
    if not ext:raise RuntimeError(str(hou.licenseCategory()))
    hip=folder/(name+'_Component.'+ext)
    if hip.exists():raise FileExistsError(hip)
    hou.hipFile.setName(hip.as_posix())
    s=hou.node('/stage')
    g=s.createNode('componentgeometry','JD_Geometry')
    g.setParms({'sourceinput':0,'partitionattribs':'materialBind','prefixpartitionsubsets':0})
    geo=g.node('sopnet/geo')
    source=geo.createNode('usdimport','LOAD_'+name)
    source.setParms({'filepath1':'$HIP/'+name+'_geometry.usdc','primpattern':'/Geometry/**/O_*'})
    render=source.createOutputNode('unpackusd::2.0','RENDER_full_resolution')
    render.setParms({'output':1,'addnameattrib':0,'addfilepathattrib':0})
    proxy=render.createOutputNode('polyreduce::2.0','PROXY_PolyReduce_30pct')
    proxy.setParms({'target':0,'percentage':30.0})
    geo.node('default').setInput(0,render)
    geo.node('proxy').setInput(0,proxy)
    geo.layoutChildren()
    lib=s.createNode('materiallibrary','JD_Materials')
    lib.setParms({'matpathprefix':'/ASSET/mtl/','materials':len(meta['materials'])})
    assign=s.createNode('componentmaterial','JD_Bindings')
    assign.setInput(0,g);assign.setInput(1,lib)
    assign.parm('nummaterials').set(len(meta['materials']))
    for i,(key,m) in enumerate(meta['materials'].items(),1):
        karma=voptoolutils._setupMtlXBuilderSubnet(destination_node=lib,name=key+'_Karma',
            mask=voptoolutils.KARMAMTLX_TAB_MASK,folder_label='Karma Material Builder',render_context='kma')
        red=lib.createNode('rs_usd_material_builder',key+'_Redshift')
        for builder in (karma,red):builder.setMaterialFlag(False)
        members=[karma,red]
        def node(t,label):
            owner=red if t.startswith('redshift::') else karma
            return owner.createNode(t,label)
        k=next(n for n in karma.children() if n.type().name()=='mtlxstandard_surface')
        r=node('redshift::StandardMaterial','RS')
        out=next(n for n in red.children() if n.type().name()=='redshift_usd_material')
        default=out.input(0)
        out.setInput(0,r)
        if default and not default.outputs():default.destroy()
        for o,rough,metal,em in [(k,'specular_roughness','metalness','emission'),(r,'refl_roughness','metalness','emission_weight')]:
            o.parmTuple('base_color').set(m['color'])
            o.parmTuple('emission_color').set(m['glow'])
            o.setParms({rough:m['rough'],metal:m['metal'],em:m['strength']})
        for tag,file in m['maps'].items():
            path='$HIP/'+file
            kt=node('mtlximage','MX_'+tag)
            kt.setParms({'signature':{'color':'color3','rough':'default','normal':'vector3'}[tag],'file':path,'filecolorspace':'srgb_texture' if tag=='color' else 'Raw'})
            rt=node('redshift::TextureSampler','RS_'+tag)
            rt.setParms({'tex0':path,'tex0_colorSpace':'sRGB' if tag=='color' else 'Raw'})
            if tag=='normal':
                kn=node('mtlxnormalmap','MX_NormalMap');kn.setInput(0,kt);kn.parm('scale').set(m['normal'])
                rn=node('redshift::BumpMap','RS_NormalMap');rn.setParms({'inputType':'1','scale':m['normal']});rn.setNamedInput('input',rt,0)
                k.setNamedInput('normal',kn,0);r.setNamedInput('bump_input',rn,0)
            elif tag=='rough':
                k.setNamedInput('specular_roughness',kt,0);r.setNamedInput('refl_roughness',rt,0)
            else:
                if m['tint']:
                    km=node('mtlxmultiply','MX_Tint');km.parm('signature').set('color3');km.setInput(0,kt);km.parmTuple('in2_color3').set(m['tint'])
                    rm=node('redshift::RSMathMulVector','RS_Tint');rm.setInput(0,rt);rm.parmTuple('input2').set(m['tint']);kt,rt=km,rm
                k.setNamedInput('base_color',kt,0);r.setNamedInput('base_color',rt,0)
        for builder in members:builder.layoutChildren()
        c=lib.createNode('collect',key);c.setInput(0,karma,0);c.setInput(1,red,0);c.setMaterialFlag(True)
        lib.setParms({'matnode'+str(i):c.name(),'matpath'+str(i):'/ASSET/mtl/'+key})
        assign.setParms({'primpattern'+str(i):'/ASSET/geo/**/JDMat_'+key,'matspecpath'+str(i):'/ASSET/mtl/'+key})
        x,y=((i-1)%2)*16,-((i-1)//2)*7
        karma.setPosition(hou.Vector2(x,y));red.setPosition(hou.Vector2(x+6,y))
        c.setPosition(hou.Vector2(x+3,y-2.5))
        box=lib.createNetworkBox();box.setComment(key+' | Karma + Redshift')
        for o in members+[c]:box.addItem(o)
        box.fitAroundContents()
    end=s.createNode('componentoutput',name);end.setInput(0,assign)
    end.parm('lopoutput').set('$HIP/component/'+name+'.usd')
    for layer in ('geo','mtl','payload','extra'):
        end.parm(layer+'layer').set(name+'_'+layer+'.usdc')
    end.parm('localize').set(0)
    end.setDisplayFlag(True);s.layoutChildren()
    stage=end.stage()
    for o in [g,lib,assign,end]:
        print(o.name(),o.errors(),o.warnings(),flush=True)
        if o.errors():raise RuntimeError(o.errors())
    check(stage,meta)
    del stage
    hou.hipFile.save(hip.as_posix())
    end.parm('execute').pressButton()
    if end.errors():raise RuntimeError(end.errors())
    result=folder/'component'/(name+'.usd')
    usd=Usd.Stage.Open(result.as_posix())
    assert UsdGeom.GetStageUpAxis(usd)=='Y' and UsdGeom.GetStageMetersPerUnit(usd)==1
    check(usd,meta)
    print('JD COMPLETE',hip,result)

if __name__=='__main__':build(Path(sys.argv[1]).resolve())
