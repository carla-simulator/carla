"""Runs inside UnrealEditor -run=pythonscript: builds the new level from plan.json.

The job is a JSON file named by LHT_JOB: {"plan": "plan.json", "out": "DIR", "force": false}. It duplicates the
source level (convert_level.sh copies a World Partition level before), moves and mirrors actors, deletes the
route planners, rebuilds the marking meshes, regenerates the routes from the target OpenDRIVE file, and saves. Results and errors go to DIR/apply.json and DIR/error.txt.
"""
# pylint: disable=import-error,broad-except,consider-using-with,too-many-locals,duplicate-code
import fnmatch
import json
import os
import traceback

import unreal

JOB = json.load(open(os.environ['LHT_JOB'], encoding='utf-8'))
OUT = JOB['out']
PLAN = json.load(open(JOB['plan'], encoding='utf-8'))
ASSETS = unreal.EditorAssetLibrary
GS = unreal
result = {'moved': 0, 'mirrored': 0, 'deleted': 0, 'meshes': [], 'warnings': []}


def copy_mesh(mesh):
    """Copies a static mesh's LOD 0 into a dynamic mesh, as dump_level.py does, so ids match."""
    dyn = unreal.DynamicMesh()
    dyn, _ = unreal.GeometryScript_AssetUtils.copy_mesh_from_static_mesh(
        mesh, dyn, unreal.GeometryScriptCopyMeshFromAssetOptions(), unreal.GeometryScriptMeshReadLOD())
    return dyn


def index_list(ids):
    """Converts a Python list of ids to a GeometryScript index list."""
    return unreal.GeometryScript_List.convert_array_to_index_list(ids)


def mirror_light(actor, recipe):
    """Mirrors a light's insides across its local YZ plane, keeping the actor at scale 1."""
    for prop, field in recipe.get('array_negate_x', {}).items():
        items = actor.get_editor_property(prop)
        for i, item in enumerate(items):
            xf = item.get_editor_property(field)
            t = xf.translation
            xf.translation = unreal.Vector(-t.x, t.y, t.z)
            item.set_editor_property(field, xf)
            items[i] = item
        actor.set_editor_property(prop, items)
    # Setting Heads reran the construction script, so fetch the components again; the setters below
    # do not rerun it, which would trash the component being edited.
    actor.modify()
    for comp in actor.get_components_by_class(unreal.SceneComponent):
        name = comp.get_name()
        if any(fnmatch.fnmatchcase(name, p) for p in recipe.get('negate_scale_x', [])):
            comp.modify()
            s = comp.get_editor_property('relative_scale3d')
            comp.set_relative_scale3d(unreal.Vector(-s.x, s.y, s.z))
        if any(fnmatch.fnmatchcase(name, p) for p in recipe.get('negate_location_x', [])):
            comp.modify()
            loc = comp.get_editor_property('relative_location')
            comp.set_relative_location(unreal.Vector(-loc.x, loc.y, loc.z), False, True)


def move_actors(actors):
    """Moves the actors of the plan and mirrors the insides of the lights."""
    recipes = PLAN['recipes']
    for name, edit in PLAN['edits'].items():
        actor = actors.get(name)
        if actor is None:
            result['warnings'].append(f'{name}: not in the level')
            continue
        loc, rot = edit['loc'], edit['rot']
        # Marks the actor's package dirty; a World Partition level saves only dirty actor packages.
        actor.modify()
        actor.set_actor_location_and_rotation(unreal.Vector(*loc), unreal.Rotator(rot[0], rot[1], rot[2]),
                                              False, True)
        if edit.get('scale'):
            actor.set_actor_scale3d(unreal.Vector(*edit['scale']))
        if edit.get('mesh'):
            actor.get_editor_property('static_mesh_component').set_static_mesh(unreal.load_asset(edit['mesh']))
        if edit.get('recipe'):
            mirror_light(actor, recipes[edit['recipe']])
            result['mirrored'] += 1
        for comp_name, world in edit.get('world_components', {}).items():
            for comp in actor.get_components_by_class(unreal.SceneComponent):
                if comp.get_name() == comp_name:
                    comp.set_world_location(unreal.Vector(*world), False, True)
                    if comp_name in edit.get('world_yaws', {}):
                        r = comp.get_world_rotation()
                        comp.set_world_rotation(unreal.Rotator(roll=r.roll, pitch=r.pitch,
                                                               yaw=edit['world_yaws'][comp_name]), False, True)
        if edit.get('tags'):
            actor.tags = list(actor.tags) + [unreal.Name(t) for t in edit['tags'] if t not in map(str, actor.tags)]
        if edit.get('disable_boxes'):
            for box in actor.get_components_by_class(unreal.BoxComponent):
                box.modify()
                box.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
                box.set_editor_property('generate_overlap_events', False)
        result['moved'] += 1


def forget_in_groups(actors, names):
    """Takes deleted lights out of the traffic light groups; a group passes a null light to the server."""
    prop = (PLAN.get('light_groups') or {}).get('property')
    if not prop or not names:
        return
    for actor in actors.values():
        # Any actor holding lights in that array property, whatever its blueprint.
        try:
            lights = list(actor.get_editor_property(prop))
        except Exception:
            continue
        if not all(x is None or isinstance(x, unreal.Actor) for x in lights):
            continue
        kept = [x for x in lights if x is not None and x.get_name() not in names]
        if len(kept) != len(lights):
            actor.modify()
            actor.set_editor_property(prop, kept)
            result.setdefault('groups_edited', []).append(actor.get_actor_label())


def rebuild_mesh(entry, actors):
    """Writes the marking mesh with its pieces removed, moved or mirrored, and puts it on its actor."""
    target = entry['target']
    if ASSETS.does_asset_exist(target):
        if not JOB.get('force'):
            raise RuntimeError(f'{target} exists; pass --force to overwrite it')
        if not ASSETS.delete_asset(target):
            raise RuntimeError(f'could not delete the old {target}; delete it by hand and run again')
    asset = ASSETS.duplicate_asset(entry['source'], target)
    sources = {}

    def source(path):
        if path not in sources:
            sources[path] = unreal.load_asset(path)
        return sources[path]

    base = copy_mesh(source(entry['source']))
    edits = unreal.GeometryScript_MeshEdits
    if entry.get('patch_material'):
        # The road has holes under the old paint; turn that paint into asphalt in a slot of its own.
        materials = asset.get_editor_property('static_materials')
        slot = len(materials)
        materials.append(unreal.StaticMaterial(material_interface=unreal.load_asset(entry['patch_material']),
                                               material_slot_name='RoadPatch'))
        asset.set_editor_property('static_materials', materials)
        unreal.GeometryScript_Materials.set_material_id_on_triangles(base, index_list(entry['patch']), slot)
        # Lay the road texture the way the road around it lays it, not by the paint's own UVs.
        for tid, corners in entry.get('patch_uvs', []):
            uv = unreal.GeometryScriptUVTriangle(uv0=unreal.Vector2D(*corners[0]), uv1=unreal.Vector2D(*corners[1]),
                                                 uv2=unreal.Vector2D(*corners[2]))
            unreal.GeometryScript_UVs.set_mesh_triangle_u_vs(base, 0, tid, uv)
    else:
        edits.delete_triangles_from_mesh(base, index_list(entry['patch']))
    for group in entry['groups']:
        piece = copy_mesh(source(group['from']))
        keep = set(group['triangles'])
        all_ids = unreal.GeometryScript_List.convert_index_list_to_array(
            unreal.GeometryScript_MeshQueries.get_all_triangle_i_ds(piece)[1])
        edits.delete_triangles_from_mesh(piece, index_list([t for t in all_ids if t not in keep]))
        for vid, p in group['positions'].items():
            edits.set_vertex_position(piece, int(vid), unreal.Vector(*p))
        if group['flip']:
            # A mirror reverses the winding; flip it back and point the normals up again.
            unreal.GeometryScript_Normals.flip_normals(piece)
            unreal.GeometryScript_Normals.recompute_normals(piece, unreal.GeometryScriptCalculateNormalsOptions())
        edits.append_mesh(base, piece, unreal.Transform())
    options = unreal.GeometryScriptCopyMeshToAssetOptions()
    unreal.GeometryScript_AssetUtils.copy_mesh_to_static_mesh(base, asset, options,
                                                              unreal.GeometryScriptMeshWriteLOD(), True)
    ASSETS.save_loaded_asset(asset)
    actor = actors[entry['actor']]
    actor.modify()
    actor.static_mesh_component.set_static_mesh(asset)
    result['meshes'].append({'asset': target, 'patched': len(entry['patch']), 'pieces': len(entry['groups']),
                             'triangles': unreal.GeometryScript_MeshQueries.get_num_triangle_i_ds(base)})


def regenerate_routes(actors):
    """Has the OpenDriveActor rebuild the route planners from the new OpenDRIVE file."""
    drives = [a for a in actors.values() if a.get_class().get_name() == 'OpenDriveActor']
    if not drives:
        result['warnings'].append('no OpenDriveActor; routes not regenerated')
        return
    drive = drives[0]
    # The routes spawn in the current level and the drive references them, so they must share a level.
    package = drive.get_path_name().split('.')[0]
    if package != PLAN['target_level']:
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        if not les.set_current_level_by_name(os.path.basename(package)):
            raise RuntimeError(f'could not make {package} the current level for the new routes')
    # Regenerating destroys the spawn points the actor lists (it made them); put back the ones it destroys.
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    points = [(a, a.get_class(), a.get_actor_location(), a.get_actor_rotation(), a.get_actor_label(),
               a.get_folder_path()) for a in eas.get_all_level_actors()
              if a.get_class().get_name() == 'VehicleSpawnPoint']
    spawners = drive.get_editor_property('add_spawners')
    # Spawn points are moved, not regenerated, so keep the actor from adding its own.
    drive.set_editor_property('add_spawners', False)
    drive.set_editor_property('generate_routes', True)
    drive.set_editor_property('add_spawners', spawners)
    for actor, cls, loc, rot, label, folder in points:
        if unreal.SystemLibrary.is_valid(actor):
            continue
        point = eas.spawn_actor_from_class(cls, loc, rot)
        point.set_actor_label(label)
        point.set_folder_path(folder)
        result['spawn_points_restored'] = result.get('spawn_points_restored', 0) + 1
    result['route_planners'] = sum(1 for a in eas.get_all_level_actors() if a.get_class().get_name() == 'RoutePlanner')


def use_sublevel_copies(target):
    """Copies the sublevels the plan edits, streams the copies in the new level instead, and loads it."""
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    subs = PLAN.get('sublevels', {})
    for src, dst in subs.items():
        if ASSETS.does_asset_exist(dst):
            if not JOB.get('force'):
                raise RuntimeError(f'{dst} exists; pass --force to overwrite it')
            if not ASSETS.delete_asset(dst):
                raise RuntimeError(f'could not delete the old {dst}; delete it by hand and run again')
        if not ASSETS.duplicate_asset(src, dst):
            raise RuntimeError(f'could not duplicate {src} to {dst}')
        ASSETS.save_asset(dst, only_if_is_dirty=False)
    les.load_level(target)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    if not subs:
        return world
    utils = unreal.EditorLevelUtils
    for src, dst in subs.items():
        level = next(lv for lv in utils.get_levels(world) if lv.get_path_name().startswith(src + '.'))
        old = unreal.GameplayStatics.get_streaming_level(world, os.path.basename(src))
        streaming = type(old)
        removed = utils.remove_level_from_world(level)
        if not removed:
            # A locked sublevel (Town01 saves its layout locked) cannot be removed, and Python cannot unlock
            # it; a streaming level marked for removal leaves the list on the next flush.
            old.set_is_requesting_unload_and_removal(True)
            unreal.GameplayStatics.flush_level_streaming(world)
            removed = unreal.GameplayStatics.get_streaming_level(world, os.path.basename(src)) is None
        added = utils.add_level_to_world(world, dst, streaming)
        result.setdefault('sublevel_swaps', []).append({'source': src, 'copy': dst, 'removed': bool(removed),
                                                        'added': str(added)})
    # save_current_level does not keep the new streaming list; save_map does.
    unreal.EditorLoadingAndSavingUtils.save_map(world, target)
    les.load_level(target)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    left = [lv.get_path_name() for lv in utils.get_levels(world) if lv.get_path_name().split('.')[0] in subs]
    if left:
        raise RuntimeError(f'the new level still streams the source sublevels {left}; nothing edited '
                           f"(swaps: {result.get('sublevel_swaps')}; levels: "
                           f'{[lv.get_path_name() for lv in utils.get_levels(world)]})')
    return world


def load_partitioned(target):
    """Loads the World Partition copy with only the actors the plan names; the others stay unloaded."""
    unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(target)
    lib = unreal.WorldPartitionBlueprintLibrary
    wanted = set(PLAN['load'])
    lib.load_actors([d.get_editor_property('guid') for d in lib.get_actor_descs()
                     if str(d.get_editor_property('name')) in wanted])
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def copy_level(source, target):
    """Duplicates a level that keeps its actors inside it, and its sublevels; returns the loaded copy."""
    if ASSETS.does_asset_exist(target):
        if not JOB.get('force'):
            raise RuntimeError(f'{target} exists; pass --force to overwrite it')
        if not ASSETS.delete_asset(target):
            raise RuntimeError(f'could not delete the old {target}; delete it by hand and run again')
    if not ASSETS.duplicate_asset(source, target):
        raise RuntimeError(f'could not duplicate {source} to {target}')
    return use_sublevel_copies(target)


def main():
    """Duplicates the source level and applies the plan to the copy."""
    source, target = PLAN['source_level'], PLAN['target_level']
    partitioned = PLAN.get('world_partition')
    world = load_partitioned(target) if partitioned else copy_level(source, target)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = {a.get_name(): a for a in eas.get_all_level_actors()}
    move_actors(actors)
    doomed = [actors[n] for n in PLAN['delete'] if n in actors]
    forget_in_groups(actors, set(n for n in PLAN['delete'] if n in actors))
    eas.destroy_actors(doomed)
    result['deleted'] = len(doomed)
    for entry in PLAN['meshes']:
        rebuild_mesh(entry, actors)
    if PLAN.get('generate_routes'):
        regenerate_routes({a.get_name(): a for a in eas.get_all_level_actors()})
    unreal.EditorLoadingAndSavingUtils.save_map(world, target)
    if partitioned:
        # Each actor is a package of its own: save the edited and new ones, delete the destroyed ones.
        unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    copies = [unreal.load_package(dst) for dst in PLAN.get('sublevels', {}).values()]
    if copies:
        unreal.EditorLoadingAndSavingUtils.save_packages(copies, False)
    with open(os.path.join(OUT, 'apply.json'), 'w', encoding='utf-8') as out:
        json.dump(result, out, indent=1)


try:
    main()
except Exception:
    with open(os.path.join(OUT, 'error.txt'), 'w', encoding='utf-8') as err:
        err.write(traceback.format_exc())
    raise
