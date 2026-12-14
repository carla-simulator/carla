"""Runs inside UnrealEditor -run=pythonscript: dumps a level's actors and its road and marking meshes.

The job is a JSON file named by LHT_JOB: {"level": "/Game/...", "out": "DIR"}. Python output does not reach
the commandlet log, so results and errors go to files in DIR.
"""
# pylint: disable=import-error,broad-except,consider-using-with
import json
import os
import struct
import sys
import traceback

import unreal

# Import semantic.py from the skill without leaving bytecode in it.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from semantic import VEHICLES, label  # noqa: E402  pylint: disable=wrong-import-position

JOB = json.load(open(os.environ['LHT_JOB'], encoding='utf-8'))
OUT = JOB['out']
RECIPES = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'references',
                                      'recipes.json'), encoding='utf-8'))
# Meshes the plan reads, by the semantic label the server gives them.
MESH_KINDS = {'RoadLines': 'marking', 'Roads': 'road'}
# A World Partition level is read in chunks of this many actors, each unloaded before the next.
CHUNK = 20000
# The labels of the meshes the plan acts on; in a World Partition level other actors are not dumped.
PLAN_LABELS = {'Roads', 'RoadLines', 'TrafficSigns'} | VEHICLES


def vec(v):
    """A vector as a rounded list."""
    return [round(v.x, 3), round(v.y, 3), round(v.z, 3)]


def rot(r):
    """A rotator as a rounded [roll, pitch, yaw] list."""
    return [round(r.roll, 3), round(r.pitch, 3), round(r.yaw, 3)]


def path_of(obj):
    """An object's path, or None."""
    return obj.get_path_name() if obj else None


def bounds(comp):
    """A component's world bounding box as [min x, min y, min z, max x, max y, max z]."""
    origin, extent, _ = unreal.SystemLibrary.get_component_bounds(comp)
    return [round(origin.x - extent.x, 1), round(origin.y - extent.y, 1), round(origin.z - extent.z, 1),
            round(origin.x + extent.x, 1), round(origin.y + extent.y, 1), round(origin.z + extent.z, 1)]


def mesh_path(comp):
    """The asset path the Tagger labels a mesh component by, or None."""
    if isinstance(comp, unreal.StaticMeshComponent):
        return path_of(comp.static_mesh)
    if isinstance(comp, unreal.SkeletalMeshComponent):
        # The Tagger labels skeletal meshes by their physics asset.
        asset = comp.get_skeletal_mesh_asset()
        return path_of(comp.get_editor_property('physics_asset_override')) or path_of(
            asset.get_editor_property('physics_asset') if asset else None)
    return None


def component(comp):
    """The transform, mesh and bounds of a component."""
    d = {'name': comp.get_name(), 'class': comp.get_class().get_name()}
    if isinstance(comp, unreal.SceneComponent):
        d['rel_loc'] = vec(comp.get_editor_property('relative_location'))
        d['rel_rot'] = rot(comp.get_editor_property('relative_rotation'))
        d['rel_scale'] = vec(comp.get_editor_property('relative_scale3d'))
        d['loc'] = vec(comp.get_world_location())
        d['rot'] = rot(comp.get_world_rotation())
        parent = comp.get_attach_parent()
        d['parent'] = parent.get_name() if parent else None
    if isinstance(comp, unreal.PrimitiveComponent):
        d['visible'] = comp.is_visible()
        d['collision'] = str(comp.get_collision_enabled())
        try:
            d['box'] = bounds(comp)
            low, high = comp.get_local_bounds()
            d['local_box'] = vec(low) + vec(high)
        except Exception:
            pass
    if isinstance(comp, (unreal.StaticMeshComponent, unreal.SkeletalMeshComponent)):
        d['mesh'] = mesh_path(comp)
    if isinstance(comp, unreal.StaticMeshComponent):
        d['materials'] = [path_of(m) for m in comp.get_materials()]
    if isinstance(comp, unreal.InstancedStaticMeshComponent):
        d['instances'] = comp.get_instance_count()
    if isinstance(comp, unreal.BoxComponent):
        d['extent'] = vec(comp.get_unscaled_box_extent())
    return d


def heads(a):
    """Positions of a traffic light's heads, which the mirror recipe flips."""
    try:
        return [vec(h.get_editor_property('Position').translation) for h in a.get_editor_property('Heads')]
    except Exception:
        return None


# CARLA base classes that say what an actor is, whatever its blueprint is called.
KINDS = [('light', 'TrafficLightBase'), ('sign', 'TrafficSignBase'), ('spawn_point', 'VehicleSpawnPoint'),
         ('route_planner', 'RoutePlanner'), ('opendrive', 'OpenDriveActor'), ('vehicle', 'CarlaWheeledVehicle')]


def kind_of(a):
    """What an actor is, by the CARLA class it derives from, or None."""
    for kind, name in KINDS:
        cls = getattr(unreal, name, None)
        if cls is not None and isinstance(a, cls):
            return kind
    return None


def sign_state(a):
    """The sign state a traffic sign or light reports to the server, or None."""
    try:
        # Printed as "<ETrafficSignState.STOP_SIGN: 12>".
        return str(a.get_editor_property('traffic_sign_state')).rsplit('.', maxsplit=1)[-1].split(':')[0]
    except Exception:
        return None


def actor(a):
    """An actor and its components."""
    parent = a.get_attach_parent_actor()
    return {
        'heads': heads(a), 'kind': kind_of(a), 'sign_state': sign_state(a),
        'name': a.get_name(), 'level': a.get_path_name().split('.')[0],
        'label': a.get_actor_label(), 'class': a.get_class().get_path_name(),
        'folder': str(a.get_folder_path()), 'tags': [str(t) for t in a.tags],
        'loc': vec(a.get_actor_location()), 'rot': rot(a.get_actor_rotation()), 'scale': vec(a.get_actor_scale3d()),
        'hidden': a.is_hidden_ed(), 'attach_parent': parent.get_name() if parent else None,
        'components': [component(c) for c in a.get_components_by_class(unreal.ActorComponent)],
    }


def copy_mesh(mesh):
    """Copies a static mesh's LOD 0 into a dynamic mesh; apply_plan.py copies it the same way, so ids match."""
    dyn = unreal.DynamicMesh()
    dyn, _ = unreal.GeometryScript_AssetUtils.copy_mesh_from_static_mesh(
        mesh, dyn, unreal.GeometryScriptCopyMeshFromAssetOptions(), unreal.GeometryScriptMeshReadLOD())
    return dyn


def dump_mesh(mesh, stem):
    """Writes a mesh's vertices, triangles and material ids, indexed by vertex and triangle id, to STEM.bin."""
    dyn = copy_mesh(mesh)
    lists = unreal.GeometryScript_List
    positions = lists.convert_vector_list_to_array(
        unreal.GeometryScript_MeshQueries.get_all_vertex_positions(dyn, False)[1])
    triangles = lists.convert_triangle_list_to_array(
        unreal.GeometryScript_MeshQueries.get_all_triangle_indices(dyn, False)[1])
    materials = lists.convert_index_list_to_array(
        unreal.GeometryScript_Materials.get_all_triangle_material_i_ds(dyn)[1])
    if len(materials) != len(triangles):
        materials = [0] * len(triangles)
    # Per-vertex UVs of channel 0, for laying road texture on patched paint the way the road lays it.
    uvs = lists.convert_uv_list_to_array(unreal.GeometryScript_UVs.get_mesh_per_vertex_u_vs(dyn, 0)[1])
    if len(uvs) == len(positions):
        with open(stem + '.uv', 'wb') as out:
            out.write(struct.pack(f'<{2 * len(uvs)}f', *[c for u in uvs for c in (u.x, u.y)]))
    with open(stem + '.bin', 'wb') as out:
        out.write(struct.pack('<ii', len(positions), len(triangles)))
        out.write(struct.pack(f'<{3 * len(positions)}f', *[c for p in positions for c in (p.x, p.y, p.z)]))
        out.write(struct.pack(f'<{3 * len(triangles)}i', *[c for t in triangles for c in (t.x, t.y, t.z)]))
        out.write(struct.pack(f'<{len(materials)}i', *materials))
    return {'vertices': len(positions), 'triangles': len(triangles)}


def holds_lights(a, classes):
    """Whether an actor's class has the array property that groups traffic lights (cached per class)."""
    cls = a.get_class().get_path_name()
    if cls not in classes:
        try:
            a.get_editor_property(RECIPES['light_groups']['property'])
            classes[cls] = True
        except Exception:
            classes[cls] = False
    return classes[cls]


def matters(a, classes):
    """Whether the plan can act on an actor: a CARLA kind, a mesh it moves or reads, or a light group."""
    if kind_of(a) is not None:
        return True
    for comp in a.get_components_by_class(unreal.MeshComponent):
        if label(mesh_path(comp)) in PLAN_LABELS:
            return True
    return holds_lights(a, classes)


def partitioned_actors(descs):
    """The actors of a World Partition level the plan can act on, loaded a chunk at a time.

    Decals carry no mesh and no CARLA kind, so they are not loaded at all."""
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    lib = unreal.WorldPartitionBlueprintLibrary
    native = [d.get_editor_property('native_class') for d in descs]
    descs = [d for d, n in zip(descs, native) if not (n and n.get_name() == 'DecalActor')]
    actors, classes = [], {}
    for i in range(0, len(descs), CHUNK):
        part = descs[i:i + CHUNK]
        guids = [d.get_editor_property('guid') for d in part]
        names = {str(d.get_editor_property('name')) for d in part}
        lib.load_actors(guids)
        actors += [actor(a) for a in eas.get_all_level_actors() if a.get_name() in names and matters(a, classes)]
        lib.unload_actors(guids)
        unreal.SystemLibrary.collect_garbage()
    return actors


def main():
    """Loads the level and dumps its actors and its road and marking meshes."""
    unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(JOB['level'])
    descs = list(unreal.WorldPartitionBlueprintLibrary.get_actor_descs() or [])
    if descs:
        actors = partitioned_actors(descs)
    else:
        actors = [actor(a) for a in unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()]
    meshes = {}
    for a in actors:
        if a['class'] != '/Script/Engine.StaticMeshActor':
            continue
        for c in a['components']:
            path = c.get('mesh') or ''
            kind = MESH_KINDS.get(label(path))
            if kind is None or path in meshes:
                continue
            stem = os.path.join(OUT, f'mesh_{len(meshes)}')
            meshes[path] = {'kind': kind, 'file': stem + '.bin', **dump_mesh(unreal.load_asset(path), stem)}
    with open(os.path.join(OUT, 'level.json'), 'w', encoding='utf-8') as out:
        json.dump({'level': JOB['level'], 'world_partition': bool(descs), 'level_actors': len(descs) or len(actors),
                   'actors': actors, 'meshes': meshes}, out)


try:
    main()
except Exception:
    with open(os.path.join(OUT, 'error.txt'), 'w', encoding='utf-8') as err:
        err.write(traceback.format_exc())
    raise
