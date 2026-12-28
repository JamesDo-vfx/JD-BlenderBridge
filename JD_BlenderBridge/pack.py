from pathlib import Path
import textwrap
d=Path(__file__).parent
base=(d/'jd_blenderbridge.py').read_text()
if '    JD_WORKER =' in base:
 base=base[:base.index('    JD_WORKER =')]+base[base.index('    class JD_OT_bridge'):]
else:
 base=base.replace('(1, 0, 1)','(1, 1, 0)').replace('    def add_ui():','''            self.layout.separator()
            self.layout.operator("wm.jd_component",icon="EXPORT")

    def add_ui():
        bpy.utils.register_class(JD_OT_component)''').replace('        bpy.utils.unregister_class(JD_PT_bridge)','        bpy.utils.unregister_class(JD_PT_bridge)\n        bpy.utils.unregister_class(JD_OT_component)')
insert='    JD_WORKER = '+repr((d/'jd_component.py').read_text())+'\n'+textwrap.indent((d/'jd_export.py').read_text(),'    ')+'\n'
src=base.replace('    class JD_OT_bridge',insert+'    class JD_OT_bridge')
src=src.replace('(1, 1, 0)','(1, 1, 2)').replace('(1, 1, 1)','(1, 1, 2)')
src=src.replace('(1, 1, 2)','(1, 1, 3)')
src=src.replace('(1, 1, 3)','(1, 1, 4)')
src=src.replace('(1, 1, 4)','(1, 1, 5)')
compile(src,'addon','exec')
(d/'jd_blenderbridge.py').write_text(src,encoding='utf8')


