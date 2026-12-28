# JD BlenderBridge

**Blender to Houdini. Automated USD workflows for VFX production.**

JD BlenderBridge is a Blender add-on designed to streamline asset transfer between Blender and Houdini Solaris. It automates USD export, geometry optimization, material reconstruction, and Houdini Component Builder setup while providing a local Python bridge for AI-assisted workflows.

## Features

### Blender Integration
- Local Python execution bridge for AI-assisted workflows.
- Direct Blender scene inspection and scripting.
- Manual bridge start and stop controls.
- Selected objects or full visible mesh export.

### USD Export
- Automated OpenUSD asset packaging.
- Collection hierarchy preservation.
- UVs, normals, and material assignments.
- Asset-prefixed geometry and texture filenames.
- Automatic texture collection.
- Version detection from Blender filenames.
- Manual export version controls.

### Houdini Solaris Integration
- Automatic Houdini HIP file generation.
- Component Geometry setup.
- Internal USD Import and Unpack USD nodes.
- Full-resolution render geometry.
- PolyReduce proxy geometry with 30% retention.
- Automatic Component Material and Component Output setup.

### Dual Renderer Support
- Karma Material Builder.
- Redshift USD Material Builder.
- MaterialX Standard Surface.
- Redshift Standard Material.
- Automatic texture connections.
- Unified Collect nodes.
- Automatic material bindings.

## Pipeline Overview

```text
Blender
   │
   └── JD BlenderBridge
          │
          ├── USD Geometry
          ├── Textures
          ├── Material Manifest
          │
          └── Houdini Solaris
                 │
                 ├── Component Geometry
                 │      ├── Render Geometry
                 │      └── PolyReduce 30% → Proxy
                 │
                 ├── Material Library
                 │      ├── Karma Material Builder ────┐
                 │      └── Redshift Material Builder ─┤
                 │                                    Collect
                 ├── Component Material
                 └── Component Output
```

## Installation

1. Download `jd_blenderbridge.py`.
2. Open Blender.
3. Navigate to **Edit → Preferences → Add-ons**.
4. Select **Install from Disk**.
5. Choose `jd_blenderbridge.py`.
6. Enable **JD BlenderBridge**.
7. Open the **3D Viewport → N Panel → JD**.

## Usage

### Export USD and Houdini Component

1. Open a versioned Blender project.
2. Click **Export USD + Houdini Component**.
3. Enter the asset name.
4. Select the Houdini Hython executable.
5. Adjust the export version if necessary.
6. Confirm the export.

### Version Management

Supported filename examples:

```text
Building_model_v001.blend
Building_model_v010.blend
Building_model_v025.blend
```

The export dialog includes manual version controls.

```text
Export Version    [ − ] [ v010 ] [ + ]
```

Changing the export version preserves the original Blender filename.

## Output Structure

```text
work/
├── Building_model_v010.blend
└── export/
    └── v010/
        ├── Building_Component.hip
        ├── Building_geometry.usdc
        ├── manifest.json
        ├── build.log
        ├── component/
        │   ├── Building.usd
        │   ├── Building_geo.usdc
        │   ├── Building_mtl.usdc
        │   └── Building_payload.usdc
        └── tex/
            ├── Building_001_BaseColor.png
            ├── Building_002_Roughness.png
            └── Building_003_Normal.png
```

## Requirements

| Software | Tested Version |
|---|---|
| Blender | 5.3.1 |
| Houdini | 22.0.508 |
| Redshift | 2027.1.0 |
| Operating System | Windows |

## Current Limitations

- Static mesh export only.
- Limited Principled BSDF translation.
- No animation, camera, or light export.
- No UDIM or complex procedural shader conversion.
- Redshift installation is required for the current dual-renderer workflow.

## Security

The local Python bridge allows external scripts to execute inside Blender. Enable it only for trusted workflows and disable it when no longer needed.

## Author

Developed by **James Do** for VFX and 3D production workflows.
