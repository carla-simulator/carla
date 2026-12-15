# Level conversion: how it works and what it works around

The skill is a beta: maps differ too much for its rules to convert every level right, so treat its output as a baseline to review, not a finished level.

## Coordinates

| Space | Units | Axes |
| --- | --- | --- |
| OpenDRIVE | metres | y up (left of +x) |
| UE world, `carla.Map` locations | centimetres in UE, metres in `carla` | y down (right of +x) |

UE = (100·x, −100·y) of OpenDRIVE. Mesh vertices are in the actor's local space; the Town10 road and marking actors have yaw 180, so their world coordinates are the mesh's negated in x and y.

## What the conversion records (`--ops`)

| `kind` | Fields | Geometric operation |
| --- | --- | --- |
| `axis` | `old`, `new` (approach axis x, y, heading, OpenDRIVE), `shift` | Reflection across the old approach axis, placed on the new one, then moved by `shift` (non-zero when the light was slid off a driving lane). |
| `road` | `road` | Lane-by-lane mirror across the road (`Road.mirror_t`): driving lanes pair from the centre out, beside the road the distance from the kerb (past parking lanes and shoulders) is kept. |
| `turn` | `road`, `moved` | Turned around in place on a one-way road; information signs also move to the same distance from the new entry. |
| `removed` | | The element no longer applies. |

Elements absent from the file were kept as they are (crosswalks, parking, regions). The planner rebuilds each operation from the source file's geometry, so a hand edit of the converted file shows up as a rigid correction from the predicted to the edited position.

## How actors are recognised

| Source | Gives |
| --- | --- |
| The CARLA class an actor derives from (`TrafficLightBase`, `TrafficSignBase`, `VehicleSpawnPoint`, `RoutePlanner`, `OpenDriveActor`) | Lights, signs and legacy stop triggers, spawn points, route planners. |
| `TrafficSignState` of a sign or light | The OpenDRIVE signal type it is tied to (`signal_types` in `references/recipes.json`). |
| The Tagger's label of a mesh, from its folder (`scripts/semantic.py`, a port of `ATagger::GetLabelByPath`) | Roads, road paint, sign plates and posts, parked vehicles. |
| Geometry: local bounds, the dumped vertices, the lane under the actor | Which part of a light is its arm, which paint actor is an arrow. |

## Traffic light blueprints

A light is mirrored inside, not by a negative actor scale: a negative actor scale breaks the trigger volumes. The planner reads each light's parts (`light_mirror` in `scripts/plan_level.py`), considering only components attached to the root directly or through scene components at its origin, and skipping the `NODE_*` parts the construction script rebuilds:

| Part | Found by | Change |
| --- | --- | --- |
| Heads | a `Heads` array of structs with a `Position` transform | `Position.Translation.X` negated; rotations kept, since housings face local Y and street-name plates read the same from both sides. |
| Arm | a mesh whose local bounds, turned into the light's frame, are longer than 1.5 m along X and lie on one side of the pole | `RelativeScale3D.X` negated. |
| Offset parts | any other part more than 1 cm off the pole along X: head shades, arm signs, trigger boxes, a pole set beside the origin | `RelativeLocation.X` negated. The server ignores blueprint trigger boxes when OpenDRIVE boxes exist (`UTrafficLightComponent::DisableBlueprintTriggers`). |

The actor yaw comes from mapping its local Y axis. The position is then fitted to the kerb:

- A pole whose kerb clearance is under 1 m, or more than 2.5 m above the source level's, slides along its arm, up to 6 m and staying within 4.5 m of its signal, to the source clearance.
- A pole that lands on a road mesh, when the source poles stand off them, or in a lane a vehicle can be in (driving, parking, shoulder, biking), when the source pole stood in none, moves to the nearest spot off the road with the source clearance. It may slide up to 25 m along the lanes it faces, which keeps its heads over the same lanes, and less far along its arm. A move toward the stop line costs less than one deeper into the junction. This happens when a far-side light of a T-junction is mirrored to the side with the side road: the plain mirror drops the pole into the side road's mouth. The hand-made `Town10HD_Opt_LHT` has two of its three such lights at the same corners, and the third on the side road's median island.
- A pole that ends more than 4.5 m from its signal takes the signal with it: the planner writes the new `s` and `t` into `plan/target.xodr`, which the run installs. The server ties a light to the nearest signal within 5 m (`GetClosestTrafficSignActor`), and the trigger boxes come from the signal references, so they stay where they were.

The stock blueprints give three shapes of this rule: Town10's lights have `Heads` and a separate arm mesh; the older lights of Town03–07 carry the arm inside the pole mesh, with fixed head shades; Town01 and Town02 have one head on a short pole set 20 cm off the origin and no arm. Each of the older lights stands on its OpenDRIVE signal, within 0.1 m.

A light whose signal the conversion removed is deleted, and taken out of the `TrafficLights` array of every actor that holds it in a `TrafficLights` array first (the traffic light groups): a group that still lists it passes a null light to `UTrafficLightController::AddTrafficLight` and the server crashes while loading the level.

A light's trigger box (`BoxTrigger`) is a component saved in the level, so it rides along with the actor. When the kerb fit moves a pole, the plan pins each box component, through `world_components`, to where the plain mirror would put it. Without that, a pole moved 17 m along its lanes takes its stop box 17 m back from the junction.

## Signs with no OpenDRIVE signal

Speed signs of the classic towns have no signal in the OpenDRIVE file, so they follow the street they stand beside:

| Where | Move |
| --- | --- |
| On a light or sign, within 1 m | With it, as a twin. |
| A plate tagged `<anything>:<label of a moved actor>`, such as `MUTCDOverlayOf:BP_SpeedLimit30` | With the actor it names. |
| Beside a two-way street | Mirrored across it with `Road.mirror_t`, keeping its distance from the kerb. |
| Beside one carriageway of a divided road: a lane of the opposite direction across the median, within `median_reach` (20 m) | Reflected across the median at the same place, since that traffic now drives on the other carriageway. A wider reach found unrelated roads and threw signs 100 m off. |
| Beside a one-way street | Same side, turned around, at the same distance from the street's new entry; every point, its boxes too, follows the road (`one_way_map`), so boxes stay on the road where it bends. |

The street is the one of the nearest driving lane; if that lane is inside a junction, the nearest lane outside it is used, since a junction connector would carry the sign to the far side of the junction. A sign more than `road_reach` (6 m) past the outermost lane of that street is not beside it and stays where it is, flagged.

A sign's trigger box is a saved component and rides along with the sign, which can be turned but not reflected; so each box is pinned, through `world_components` and `world_yaws`, to its own position and direction moved by the same mapping as the sign. Without that, a mirrored speed sign's box stayed on the sign's old side of the road, off it; and a box far from its sign (some stand 30 m down the road from their post, in the original too) kept the sign's rotation where the road bends. A twin, a second sign on the same post, takes the mapping of the sign it stands with for its boxes. Across a road, a box's direction is reflected exactly about the road's direction; measuring the mirror of a point beside it turned boxes that span both directions (centred on the centre line, as in Town05) by 90 degrees.

The yaw of a sign mirrored across a road is reflected exactly about the road's direction at the sign, as measuring the mirror of a point beside it skews the result where lane widths differ. A sign facing along its road, within 10°, keeps its yaw, parallel to its counterpart across the road.

A sign may not land in a lane a vehicle can be in, nor on the asphalt, unless it stood there in the source level; and never inside a junction or on the asphalt beside one (between merging lanes, say), wherever it stood. Such a sign is pushed out along the lane normal to the first clear spot plus `kerb_margin` (20 cm), and flagged if there is none within 6 m.

## Legacy stop triggers

The older towns stop vehicles with sign actors that have no mesh, only box components the server checks for vehicles (`BP_Stop`, `BP_StopInvisible`, and the four-way `BP_TurnBasedStop`, whose box spans the junction). A stop can hold two boxes: one at the junction entry where vehicles stop, and one in the junction watching the cross traffic, as at Town03's roundabout.

| Case | Move |
| --- | --- |
| The stop box (the box nearest the actor) approaches on a two-way street | Every box is reflected onto the opposite lane of its own street, when that street lies within `street_reach` (15 m); otherwise with the stop box. |
| The stop box approaches on one carriageway of a divided street, such as a roundabout arm split by an island | Reflected across the median, onto the carriageway that now enters. |
| The stop box approaches on a plain one-way street | All its boxes are buried `buried_depth` (1 km) under the road: the traffic now leaves the junction there. Turning their collision off does not stick, since the blueprint restores it when the level loads. |

A reflected stop must still give way to someone. The stop box's lane on the converted map is followed into the junction ahead; the stop stays only if one of its manoeuvres crosses, or leaves the junction on the same lane as, a manoeuvre from another road. Otherwise it now stands on plain lanes (the OpenDRIVE file still calls the place a junction) and is buried like the one-way ones. Every lane passed on the way in counts as the stop's own, in 0.25 m steps, since a road shorter than a metre can sit just before the junction; manoeuvres are followed out of the junction across chained junction lanes. A box covering the whole junction (wider than `junction_box`, 10 m, both ways), a four-way stop, is not judged.

Stop paint belongs to its stop. Each STOP text and stop line (`stop_boxes.paint` in `recipes.json`) is linked, in the source level, to the legacy stop with a box nearest it on the same street lane, within `paint_reach` (12 m). When that stop is buried, its paint is patched over as usual but not painted again at its new place.

The street of a box is the one its lane comes from, found by walking back out of the junction. Taking the junction connector instead turned every box around along the connector, onto the far side of the junction or onto another approach's box. A box beyond the end of its street keeps its distance past the end when reflected. Verify checks every pinned and buried box, in 3D.

Known limit: on a lopsided junction (a branch on one side only), a box that watches the branch's traffic can land off the road on the other side, where it watches nothing.

`actor.trigger_volume` and `get_stop_waypoints()` use only the first OpenDRIVE box of a light, whose order follows how the server walks the roads. Two levels with the same references can report different first boxes; compare the boxes, not one of them.

## Road paint

| Fact | Consequence |
| --- | --- |
| The road meshes are cut around the paint: there is no road under it. | Old paint is kept as asphalt (a `RoadPatch` slot), never deleted. Its material is the most common among the road triangles nearest the patched paint: the first road material of a level can be a sidewalk's (Town03's first road mesh, a ramp, uses `Pathway`), and the mesh order changes between editor loads. |
| Paint and road map their textures differently: the classic towns' roads project UVs from the plane, 1 per metre, turned 90° against the paint's. With the paint's own UVs, the patch's asphalt grain ran the other way and looked like sidewalk. | The dump writes each road mesh's per-vertex UVs (`mesh_N.uv`); where they are a planar projection, the plan fits that plane and gives every patched triangle the UVs the nearest road mesh would have there. Roads whose UVs are not planar (Town10) keep the paint's UVs. |
| Paint lies flush with the road edge of its hole. | Moved paint is laid 1.5 cm above the highest road vertex within 40 cm, or it hides under the intact road. |
| A stencil's OpenDRIVE reference point can sit at either end of the paint. | The footprint reaches the object's full length both ways, and only whole paint islands are taken. |
| Each letter of a STOP text is its own island, and the texts of two lanes can sit 0.6 m apart. | Letters closer than `word_gap` (45 cm) form a word; the whole word goes to the text whose reference point is nearest its centre. Only compact islands count as letters (no longer than the stencil, at most `letter_aspect` times longer than wide), so lane lines beside the text stay. |
| Moving each text's own paint split words between lanes or left letters behind. | Every STOP text is repainted from one template, the text whose paint has the most common size, centred on its new lane and facing its traffic as the template faced its own; the old paint is patched as usual. |
| A stop line also reaches over the STOP text. | A letter claimed by both goes to the text. |
| Lane dashes run beside arrows and inside their reach. | Islands whose centre is more than half the object's width off its axis are left. |
| Stop lines join the lane edges in one island. | For line objects, only the triangles along the line are taken. |
| Two stencils can reach the same island. | It goes to the one whose reference point is nearest. |
| The paint material uses world-aligned wear. | Moved paint can look more or less worn than before; it is cosmetic. |
| Arrow shapes come only from the map's own arrows. | A repainted arrow uses an arrow of the map whose turns match the lane, learnt from the source map's arrows. |
| An arrow must say what its lane allows. | What a painted arrow marks is read from its own source lane (left and right swapped when mirrored), not from the map-wide meaning of its shape name, which RoadRunner exports use inconsistently (Town04 `Stencil_ArrowType4L` marks a right exit). Kept only if it marks exactly the turns of its new lane; else repainted with a map arrow that does, or removed. Removed when its new place is in a junction (the mirror can move it past the junction edge) or when no junction lies ahead of it. A turn arrow whose new lane only goes straight is removed, not repainted as a straight arrow. |
| An OpenDRIVE stencil object can stand metres from its paint (Town03 object 2205, 4.6 m). | When no paint lies under an object, an unclaimed island of the object's size along its axis, within `stray_reach` (8 m), is taken; the report flags it. |
| Stop paint mirrored onto lanes that cross nothing marks no stop. | Stop lines and STOP text are removed when no lane under them leads into a crossing or merging manoeuvre (the legacy stops' `conflicts` test). No new stop lines are painted. |
| Paint is found only through OpenDRIVE objects. | Paint with no object near it, or fused with a lane line into one island, is invisible to the plan and stays as in the source level, wrong or not; only a review in the editor finds it. |

## Arrow actors

Some levels place each arrow as an actor of its own, mostly without an OpenDRIVE object. The planner takes a road-paint actor for an arrow when its mesh is one paint island authored around its pivot (road paint baked in world coordinates sits far from its pivot), flat, on a driving lane, 1–7 m along the lane and not wider across than 1.5 times that (stop lines are; lane lines are too thin). In Town03–07 these are the `ArrowsFloor` meshes. Their local Y runs along the lane, so a negative scale X mirrors the arrow left to right:

| Mesh | Scale X > 0 | Scale X < 0 |
| --- | --- | --- |
| `flecha_recto*` | straight | straight |
| `flecha_recto_i_giro*` | straight and right | straight and left |
| `flecha_giro*` | right | left |

The planner learns this table from the source lanes instead of trusting it, and swaps mesh or sign when the new lane allows other turns.

## Streamed sublevels

| Quirk | Work-around |
| --- | --- |
| `LevelStreaming.world_asset` is read-only from Python. | `EditorLevelUtils.remove_level_from_world`, then `add_level_to_world` with the copy and the original streaming class. |
| `remove_level_from_world` refuses a locked sublevel (Town01 saves `T01_Layout` locked), and `bLocked` is not exposed to Python. | `set_is_requesting_unload_and_removal(True)` on its streaming level, then `GameplayStatics.flush_level_streaming`. |
| `EditorAssetLibrary.delete_asset` can fail without an error on a map left half-written by a crashed run. | The apply step stops and names it; delete the file by hand. |
| `LevelEditorSubsystem.save_current_level` drops the new streaming list. | `EditorLoadingAndSavingUtils.save_map`, then reload the level before editing. |
| Route planners spawn in the current level, and the `OpenDriveActor` references them; a reference across levels makes the sublevel unsaveable (`Illegal reference to private object`). | Make the drive's sublevel current (`set_current_level_by_name`) before `generate_routes`. |
| Regenerated route planners reuse the names of deleted ones. | The verify step does not count them as undeleted. |

## World Partition levels

A World Partition level (Town11, Town12, Town13, Town15, the digital twins) keeps each actor in a package of its own under `__ExternalActors__`, and the editor loads only what is asked for. The new level goes next to the source one, in the same folder, with its OpenDRIVE file and navmesh in that folder's `OpenDrive/` and `Nav/`; the xodr lookup searches the content folder recursively, so the server finds it.

| Step | What changes |
| --- | --- |
| Dump | The actor descriptors list every actor; they are loaded 20000 at a time (about 12 s per chunk, 4 min for Town13's 359000), and only the actors the plan can act on are kept: a CARLA kind, a mesh labelled `Roads`, `RoadLines`, `TrafficSigns` or a vehicle, or a class with the light-group array. Decals carry no mesh and no kind, so they are never loaded. |
| Copy | `convert_level.sh` runs `WorldPartitionBuilderCommandlet -Builder=WorldPartitionRenameDuplicateBuilder -NewPackage=<target>`, which copies the level and every actor package cluster by cluster, keeping actor names. Save As would load the whole world first. |
| Apply | Loads the copy and only the actors the plan names (`plan.json` `load`), edits them, and saves the dirty packages, which also deletes the packages of destroyed actors. |

Town11, Town12 and Town13 hold no lights, signs, spawn points or route planners: the server builds them from the OpenDRIVE file. Their conversion is the file, the per-tile road and marking meshes, and the highway signage.

| Quirk | Work-around |
| --- | --- |
| `WorldPartitionBlueprintLibrary.get_actor_descs` returns the array (no success flag), and `FActorDesc` fields need `get_editor_property`. | As written in `dump_level.py`. |
| Moving an actor with `set_actor_location_and_rotation` does not mark its package dirty, so the save skips it. | `actor.modify()` before every edit. |
| `OpenDriveActor.generate_routes` destroys the spawn points it lists in `VehicleSpawners` (a `UPROPERTY()` Python cannot reach); unloading them does not help, as resolving the reference loads them again. | The apply step records the spawn points before regenerating and spawns again the ones destroyed, with their planned transform, label and folder; the verify step matches those by label. |

Town15's road paint lives in `Static/Ground/Town15/` and is labelled `Ground` by the Tagger (and in semantic segmentation), so the plan finds no paint under its marking objects and leaves it unchanged; its report flags each one.

## Headless editor quirks

| Quirk | Work-around |
| --- | --- |
| Python `print` output does not reach the commandlet log. | Scripts write JSON and `error.txt` to their output directory. |
| `StaticMeshEditorSubsystem` is `None` in a commandlet. | GeometryScript (`GeometryScript_AssetUtils.copy_mesh_from_static_mesh`, `GeometryScript_MeshEdits`, `GeometryScript_List`). |
| `GeometryScript_MeshQueries.get_num_triangle_i_ds` returns the largest id, not the count, after deletions. | Count from the id list. |
| Dynamic mesh ids from `copy_mesh_from_static_mesh` are stable between processes. | The dump and the apply step copy meshes the same way, so plan ids match. |
| `set_editor_property` on a blueprint component reruns the construction script and trashes the component being edited. | `modify()`, then `set_relative_scale3d` / `set_relative_location`, on components fetched after the last rerun. |
| `get_editor_property('Heads')` returns copies. | Edit each item, write it back into the array, then set the whole array. |
| Loading a second level and exporting it in the same process can crash. | One level per editor process. |
| `OpenDriveActor.generate_routes` builds routes from the level's OpenDRIVE file and, with `add_spawners`, adds spawn points. | The new OpenDRIVE file is written first; `add_spawners` is off while the routes regenerate. |

## Signs from the OpenDRIVE file (`--signs xodr`)

Moving sign actors and their boxes by mirror needs a symmetric junction: on a lopsided one (Town04's interchanges, Town06's T-junctions) the planner has to guess each sign's street and side. With `--signs xodr`, `preconvert_signs.py` first writes every stop, yield and speed-limit sign into a copy of the OpenDRIVE file, and the conversion then moves signals and references the way it moves the map's own:

| Sign | Written as |
| --- | --- |
| Sign with a mesh, legacy stop trigger (`BP_Stop`, no mesh) | A `<signal>` on the road its box covers, at the actor's s, on the kerb side of the lanes it governs and valid on none; `<signalReference>`s that make the server build its box again. The server puts a stop box 3 m and a speed box 0.35 lane widths before its reference, so each reference stands that far past the hand-placed box. A stop or yield within 15 m of a junction is referenced on the junction lanes its lanes feed, as CARLA's own maps are, so the server also builds its check boxes and the converter rebuilds the references per approach. |
| All-way stop (`BP_TurnBasedStop`, a box over the junction) | One stop per junction, referenced on every junction lane. Vehicles stop, then go: the turn-based logic of the Blueprint is lost. |
| Sign tied to a signal already | Kept: the server spawns it from the file. |
| Two signs of one type and value within 6 m (a post seen from two roads) | One signal. The server gives a signal any sign actor of its type within 5 m, so two signals there would leave one without boxes. |

Speed limits keep the value vehicles get in the source level. Since #9957 a vehicle takes the map's limit where there is one: the road's `<speed>`, lowered by the 274 signals passed on the road; a junction road without `<speed>` keeps the limit of the road the vehicle came from. Only elsewhere does the last speed box crossed decide. So a speed sign tied to a `Speed_N` object keeps the object (CARLA reads it as a 274 signal in mph and spawns its sign) and only the actor is deleted, and any other speed sign gets references only on roads without `<speed>` and on junction roads entered from them. Elsewhere its signal is written with no reference: the sign shows and, as today, sets no limit; `diagnose.py` flags its box `no_lane`.

The plan deletes each sign actor the preconverter listed, its MUTCD overlay and the plates hanging on it, and plans everything else as without the option. A stop or yield referenced on an ordinary road is dropped from the converted file when its lanes led to a crossing or merge in the source and lead to none after the conversion, like the legacy stops the mirror buries.

Checks in `scripts/regression/`. Offline: `signal_objects.py SOURCE.xodr TARGET.xodr` fails when a `Speed_N` or `Stencil_STOP` object that governed lanes in the source governs none after the conversion, which the traffic checks miss on junction roads. Each of the others runs on a server: `compare_boxes.py` (the boxes the server builds on a same-rule copy, `signs_level.sh`, against the hand-placed ones), `traffic.py` (seeded Traffic Manager runs, recording each vehicle's speed limit per lane) and `speed_limits.py` (the limit per lane of two sets of runs; `--mirror SOURCE.xodr` compares a converted level with its source, lane by mirrored lane). On Town01–07 and Town10HD, 50 vehicles for 75 s, seeds 1–3:

| Town | Speed-limit lanes that differ from the source, mirror / `--signs xodr` | Wrong-way samples, mirror / xodr | Notes |
| --- | --- | --- | --- |
| Town01, Town02 | 0 / 0 | 0 / 0 | Same traffic on both. |
| Town03 | 1 / 1 | 0 / 0 | The same lane, which takes both limits depending on the road a vehicle came from. |
| Town04 | 4 / 3 | 0 / 0 | No vehicle stuck at the end of any seed on xodr (13 over the three seeds on mirror). The lanes that differ take two limits on the source too. |
| Town05 | 1 / 0 | 0 / 0 | |
| Town06 | 13 / 0 | 0 / 0 | |
| Town07 | 7 / 2 | 0 / 0 | Mirror lowered five lanes from 64 or 56 km/h to 40 or 30; the two left take both limits, as on mirror. |
| Town10HD | 0 / 0 | 0 / 0 | Mirror leaves 6 stops and yields with no box; xodr none. |

Known limits: the spawned signs are CARLA's stock models, so the classic towns' MUTCD look is lost; a `Speed_N` or `Stencil_STOP` object on a junction road stays on that road and is turned to face its lanes, so on Town04's interchanges a sign can stand 15–40 m from the lanes it governs, across them (`diagnose.py` flags 17 such signs `far_side`, on both paths).

## Checked on Town10HD_Opt

Against the hand-made `Town10HD_Opt_LHT` (content branch `marcos/ue58_Town10LHT`):

- All 10 signs within 0.1 m, and 10 of 15 lights within 0.4 m and 1.2°, of the hand-placed ones. Lights 943 and 958 differ by 8 and 18 m, where the designer moved their signals by hand; 961, 959 and 962 by 1.5, 2.1 and 4.0 m along their arms.
- Heads and arms mirrored as in the hand-made level; plates follow their own pole instead of staying at the old corner.
- `check_live.py`: every light and sign tied to a signal, 27 of 29 lights on the left of the lanes they stop.
- 50 seeded autopilot vehicles for 75 s: 0 wrong-way samples and 0 collisions on both levels.

## Checked on Town01–07

Each `_Opt` town converted and verified (`PASS` on every actor, deletion and marking mesh), then 50 seeded autopilot vehicles drove 75 s on the LHT level and on its RHT source:

| Town | Lights on the left of their lanes | Wrong-way samples | Collisions LHT / RHT | Stuck at the end LHT / RHT |
| --- | --- | --- | --- | --- |
| Town01 | 36 of 36 | 0 | 0 / 0 | 1 / 3 |
| Town02 | 24 of 24 | 0 | 0 / 0 | 4 / 5 |
| Town03 | 53 of 55 | 0 | 1 / 2 | 3 / 5 |
| Town04 | 50 of 50 | 0 | 1 / 0 | 3 / 4 |
| Town05 | 112 of 112 | 1 | 0 / 1 | 11 / 8 |
| Town06 | 65 of 70 | 0 | 3 / 5 | 10 / 0 |
| Town07 | 17 of 19 | 0 | 3 / 3 | 8 / 1 |

Town07's stuck count is within the spread of seeds on both levels (RHT 4–9, LHT 2–11 over seeds 1–3). Town06's is not (RHT 0–1, LHT 5–10, about 20% less distance): its vehicles wait at junctions 798 and 1050, which have no lights. Under RHT they are splits; reversed, they are merges, where the Traffic Manager's handling of unsignalised junctions can leave both streams yielding. The junction signals are not the cause: a per-phase check finds no conflicting movements green together in any Town06 junction after the converter fix for reversed one-way approaches.

