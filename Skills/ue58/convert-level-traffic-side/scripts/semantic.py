"""The semantic label CARLA's Tagger gives a mesh from its asset path (Game/Tagger.h, GetLabelByPath).

The level tools classify meshes the way the server does, so a map that follows CARLA's content layout needs
no per-map rules: roads, road paint, signs and vehicles are found by the folder their meshes live in.
"""

# Folder names the Tagger maps to a label, as in ATagger::GetLabelByFolderName.
LABELS = {
    'Building': 'Buildings', 'Fence': 'Fences', 'Pedestrian': 'Pedestrians', 'Pole': 'Poles', 'Other': 'Other',
    'Road': 'Roads', 'RoadLine': 'RoadLines', 'SideWalk': 'Sidewalks', 'TrafficSign': 'TrafficSigns',
    'Vegetation': 'Vegetation', 'Car': 'Car', 'Wall': 'Walls', 'Sky': 'Sky', 'Ground': 'Ground',
    'Bridge': 'Bridge', 'RailTrack': 'RailTrack', 'GuardRail': 'GuardRail', 'TrafficLight': 'TrafficLight',
    'Static': 'Static', 'Dynamic': 'Dynamic', 'Water': 'Water', 'Terrain': 'Terrain', 'Truck': 'Truck',
    'Motorcycle': 'Motorcycle', 'Bicycle': 'Bicycle', 'Bus': 'Bus', 'Rider': 'Rider', 'Train': 'Train',
    'Rock': 'Rock', 'Stone': 'Rock', 'Bush': 'Vegetation',
}
VEHICLES = {'Car', 'Truck', 'Bus', 'Motorcycle', 'Bicycle'}


def label(path):
    """The Tagger's label for an asset path, or None."""
    if not path:
        return None
    parts = path.split('.')[0].split('/')
    if not path.startswith('/Game/'):
        # Content packs: the folder after the first "Static" names the label.
        for i in range(1, len(parts) - 1):
            if parts[i] == 'Static':
                if parts[i + 1] in LABELS:
                    return LABELS[parts[i + 1]]
                break
    primary = 5 if 'UE5UseOnly' in path else 4
    if len(parts) > primary and parts[primary] in LABELS:
        return LABELS[parts[primary]]
    # Content outside /Game/Carla/Static/<Label>/: the labelled folder nearest the asset wins.
    for part in reversed(parts[:-1]):
        if part in LABELS:
            return LABELS[part]
    return None
