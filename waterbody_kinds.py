"""
The kinds of waterbody that the All years view compares, and which kind each site is.

Used by cwqt_visualize.py ("Recovery after rain") and topic_pages.py ("Why some waterbodies are cleaner than
others", where they're called types). To move something, change it here: the charts and the lists behind the
"i" buttons follow.

A site is the kind its waterbody is listed under in KINDS, unless SITES says otherwise. A waterbody that isn't
listed anywhere is left out of these charts, and the daily run prints a note naming it.
"""

# "why" is the sentence under each kind's name. "tidal" puts it under Tidal waters or Fresh water. "color" is its line in
# "Recovery after rain". Fresh water is dashed there, because seven colors alone can't all be told apart by people who are
# color-blind; the five solid ones were checked against each other for that.
KINDS = {
    "Open coast & beaches": {
        "tidal": True, "color": "#5fb0ea", "why": "Open to the ocean, which dilutes pollution and carries it away.",
        "waterbodies": ["Coney Island Channel", "Lower Bay", "Raritan Bay"]},
    "Major rivers & harbor": {
        "tidal": True, "color": "#0d4ab2", "why": "Deep and wide, with strong tides that keep the water moving.",
        "waterbodies": ["Hudson River", "East River", "Harlem River", "Buttermilk Channel", "New York Bay", "Upper Bay", "Kill Van Kull",
                        "Arthur Kill", "Bay Ridge Channel", "Gravesend Bay"]},
    "Bays, coves & basins": {
        "tidal": True, "color": "#1c8f7a", "why": "Tidal but partly enclosed, so the water is replaced more slowly.",
        "waterbodies": ["Flushing Bay", "Little Neck Bay", "Jamaica Bay", "Sheepshead Bay"]},
    "Smaller tidal rivers": {
        "tidal": True, "color": "#b065d0", "why": "Well flushed near the mouth, but long and narrow, with less mixing upstream.",
        "waterbodies": ["Hackensack River", "Raritan River"]},
    "Tidal creeks & canals": {
        "tidal": True, "color": "#e8602c", "why": "Narrow, and many are closed at one end, so tides push the same water back and forth.",
        "waterbodies": ["Newtown Creek", "Gowanus Canal", "Coney Island Creek", "Flushing Creek", "Bronx River", "Bronx Kill",
                        "Hutchinson River", "Rahway River"]},
    "Freshwater streams": {
        "tidal": False, "color": "#a11d4b", "why": "Always flowing, but small, with no tide to dilute the runoff and sewage they carry.",
        "waterbodies": ["Saw Mill River", "Grassy Sprain Brook"]},
    "Lakes": {
        "tidal": False, "color": "#8f7a1a", "why": "Little water flows through, so what washes in tends to stay.",
        "waterbodies": ["Prospect Park Lake", "Meadow Lake", "Willow Lake", "Kissena Lake", "Van Cortlandt Park Lake"]},
}

# Single sites that are a different kind from the rest of their waterbody: site ID -> (kind, name in the list).
# The Bronx River is fresh water upstream of East Tremont Avenue (NYC DEP), which includes River Park.
_BRONX = ("Freshwater streams", "Bronx River above East Tremont Avenue")
SITES = {
    2: ("Bays, coves & basins", "Wallabout Channel"), 15: ("Bays, coves & basins", "Anable Basin"),
    55: ("Bays, coves & basins", "Bushwick Inlet"), 74: ("Bays, coves & basins", "Bush Terminal inner lagoon"),
    27: ("Bays, coves & basins", "Paerdegat Basin"), 155: ("Bays, coves & basins", "Atlantic Basin"),
    88: ("Tidal creeks & canals", "Hammond Creek"), 99: ("Tidal creeks & canals", "Gerritsen Creek"),
    104: ("Freshwater streams", "Raritan River at Piscataway"),
    **{i: _BRONX for i in (151, 150, 44, 149, 148, 147, 146, 907, 905, 904, 903, 902, 901)},
}

# Clearer names for some waterbodies in the lists
NAMES = {"Coney Island Channel": "Coney Island and Brighton beaches", "Lower Bay": "Staten Island's south shore beaches (Lower Bay)",
         "Raritan Bay": "Raritan Bay at South Amboy", "Bay Ridge Channel": "Bush Terminal north embayment",
         "Bronx River": "Bronx River below East Tremont Avenue", "Raritan River": "Raritan River up to New Brunswick"}

# Waterways with several sites, listed from the one nearest open water to the farthest upstream. Only seasons in
# which all of a waterway's sites here were sampled are used.
UPSTREAM = {
    "Hackensack River": [110, 114, 111, 113, 112],
    "Raritan River": [101, 103, 102, 105, 104],
    "Rahway River": [133, 134, 135],
    "Bronx River": [85, 33, 34, 151, 150, 149, 148, 147, 146],
    "Flushing Bay and Creek": [109, 56, 70],
    "Newtown Creek": [94, 121, 77, 28, 79, 80],
}


def kind_of(site_id, waterbody: str) -> str:
    """'Lakes', or '' for a waterbody that isn't listed."""
    if int(site_id) in SITES:
        return SITES[int(site_id)][0]
    return next((k for k, v in KINDS.items() if waterbody in v["waterbodies"]), "")


def name_of(site_id, waterbody: str) -> str:
    """What the site's waterbody is called in its kind's list."""
    return SITES[int(site_id)][1] if int(site_id) in SITES else NAMES.get(waterbody, waterbody)
