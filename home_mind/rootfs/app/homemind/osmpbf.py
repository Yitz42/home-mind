"""Named places from an OpenStreetMap .osm.pbf extract, without osmium: the file's blocks are zlib-compressed
protobuf, decoded here with numpy so a state-sized extract (tens of millions of nodes) reads in minutes.

Two passes. The first keeps every node with a place tag (shop, amenity, ...) and remembers, for every way with one
(a building drawn as an outline), its first node; the second finds where those nodes are. A way's place is put at
its first corner, which is within a building's width of its middle.

Only the parts of the format that Geofabrik's extracts use are read: dense nodes, plain nodes and ways.
"""
import struct
import zlib

import numpy as np

# OSM tags -> the same place kinds as Geofabrik's free shapefiles (library.KIND_WORDS uses them)
AMENITY = {"pharmacy", "restaurant", "cafe", "fast_food", "bank", "atm", "hospital", "clinic", "doctors", "dentist",
           "veterinary", "library", "post_office", "police", "fire_station", "fuel", "cinema", "theatre", "school",
           "college", "university", "bar", "pub", "biergarten", "car_wash", "car_rental", "bicycle_rental",
           "community_centre", "townhall", "courthouse", "nursing_home", "marketplace", "kindergarten", "food_court",
           "nightclub", "arts_centre", "post_box", "bus_station", "ferry_terminal", "toilets", "drinking_water",
           "ice_cream", "charging_station"}
AMENITY_AS = {"townhall": "town_hall", "toilets": "toilet", "marketplace": "market_place"}
SHOP_AS = {"hardware": "doityourself", "doityourself": "doityourself", "books": "bookshop", "alcohol": "beverages",
           "wine": "beverages", "bicycle": "bicycle_shop", "toys": "toy_shop", "mobile_phone": "mobile_phone_shop",
           "computer": "computer_shop", "electronics": "computer_shop", "pet": "pet_shop", "shoes": "shoe_shop",
           "car": "car_dealership", "car_repair": "car_repair", "gift": "gift_shop", "jewelry": "jeweller",
           "sports": "sports_shop", "outdoor": "outdoor_shop", "furniture": "furniture_shop", "beauty": "beauty_shop",
           "stationery": "stationery", "newsagent": "newsagent", "garden_centre": "garden_centre", "mall": "mall",
           "department_store": "department_store", "supermarket": "supermarket", "convenience": "convenience",
           "bakery": "bakery", "clothes": "clothes", "florist": "florist", "hairdresser": "hairdresser",
           "laundry": "laundry", "dry_cleaning": "laundry", "optician": "optician", "greengrocer": "greengrocer",
           "chemist": "chemist", "butcher": "butcher", "kiosk": "kiosk", "variety_store": "general",
           "general": "general", "tyres": "car_repair"}
LEISURE_AS = {"park": "park", "playground": "playground", "dog_park": "dog_park", "sports_centre": "sports_centre",
              "fitness_centre": "sports_centre", "swimming_pool": "swimming_pool", "golf_course": "golf_course",
              "stadium": "stadium", "ice_rink": "ice_rink", "nature_reserve": "park", "picnic_table": None}
TOURISM_AS = {"hotel": "hotel", "motel": "motel", "museum": "museum", "zoo": "zoo", "attraction": "attraction",
              "viewpoint": "viewpoint", "camp_site": "camp_site", "picnic_site": "picnic_site",
              "information": "tourist_info", "guest_house": "guesthouse", "hostel": "hostel", "theme_park": "theme_park",
              "bed_and_breakfast": "bed_and_breakfast", "artwork": None}
RELIGION_AS = {"christian": "christian", "jewish": "jewish", "muslim": "muslim", "hindu": "hindu",
               "buddhist": "buddhist"}


def place_kind(tags):
    """The place kind for a tag dict, or None (an untagged corner, a road, an address)."""
    a = tags.get("amenity")
    if a == "place_of_worship":
        r = RELIGION_AS.get(tags.get("religion", ""), "place_of_worship")
        d = tags.get("denomination", "")
        if r in ("jewish", "christian") and d in ("orthodox", "reform", "conservative", "catholic", "baptist",
                                                  "methodist", "lutheran", "anglican", "evangelical"):
            return f"{r}_{'catholic' if d == 'catholic' else d}"
        return r
    if a in AMENITY:
        return AMENITY_AS.get(a, a)
    s = tags.get("shop")
    if s:
        return SHOP_AS.get(s, s if s.isidentifier() else None)
    for key, table in (("leisure", LEISURE_AS), ("tourism", TOURISM_AS)):
        v = tags.get(key)
        if v in table:
            return table[v]
    if tags.get("railway") == "station":
        return "railway_station"
    if tags.get("aeroway") == "aerodrome":
        return "airport"
    if tags.get("highway") == "services":
        return "service"
    return None


# ---- protobuf --------------------------------------------------------------------------------------------------

def _varint(buf, pos):
    out = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        out |= (b & 0x7F) << shift
        if b < 0x80:
            return out, pos
        shift += 7


def fields(buf):
    """(field number, wire type, value) for a message: value is an int for varints, bytes for length-delimited."""
    pos, n = 0, len(buf)
    while pos < n:
        key, pos = _varint(buf, pos)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, pos = _varint(buf, pos)
        elif wt == 2:
            ln, pos = _varint(buf, pos)
            v = buf[pos:pos + ln]
            pos += ln
        elif wt == 1:
            v = buf[pos:pos + 8]
            pos += 8
        elif wt == 5:
            v = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"wire type {wt}")
        yield f, wt, v


def small(buf):
    """The varints in a short packed field, as a list (numpy costs more than it saves on a few bytes)."""
    out, pos, n = [], 0, len(buf)
    while pos < n:
        v, pos = _varint(buf, pos)
        out.append(v)
    return out


def packed(buf):
    """All varints in a packed field, as uint64, vectorised."""
    if not buf:
        return np.zeros(0, np.uint64)
    b = np.frombuffer(buf, np.uint8)
    ends = np.flatnonzero(b < 0x80)
    if not len(ends):
        return np.zeros(0, np.uint64)
    b = b[:ends[-1] + 1]                # a number cut off at the end isn't one
    starts = np.empty_like(ends)
    starts[0] = 0
    starts[1:] = ends[:-1] + 1
    lens = ends - starts + 1
    pos = np.arange(len(b)) - np.repeat(starts, lens)
    shifted = (b & 0x7F).astype(np.uint64) << (7 * pos).astype(np.uint64)
    return np.add.reduceat(shifted, starts)


def zigzag(v):
    """Zigzag-decode uint64 varints to int64 (a logical shift, so huge values come out right too)."""
    one = np.uint64(1)
    return ((v >> one) ^ (np.uint64(0) - (v & one))).astype(np.int64)


def _int64(v):
    return v - (1 << 64) if v >= 1 << 63 else v


def zigzag1(v):
    return (v >> 1) ^ -(v & 1)


def blocks(f):
    """Each OSMData block's decompressed bytes."""
    while True:
        head = f.read(4)
        if len(head) < 4:
            return
        hlen = struct.unpack(">I", head)[0]
        btype, size = "", 0
        for fn, _, v in fields(f.read(hlen)):
            if fn == 1:
                btype = bytes(v).decode()
            elif fn == 3:
                size = v
        blob = f.read(size)
        if btype != "OSMData":
            continue
        raw = None
        for fn, _, v in fields(blob):
            if fn == 1:
                raw = bytes(v)
            elif fn == 3:
                raw = zlib.decompress(v)
        if raw is not None:
            yield raw


def _block_parts(raw):
    strings, groups, gran, lat_off, lon_off = [], [], 100, 0, 0
    for fn, _, v in fields(raw):
        if fn == 1:
            strings = [bytes(s).decode("utf-8", "replace") for f2, _, s in fields(v) if f2 == 1]
        elif fn == 2:
            groups.append(v)
        elif fn == 17:
            gran = v
        elif fn == 19:
            lat_off = _int64(v)               # plain int64, not zigzag
        elif fn == 20:
            lon_off = _int64(v)
    return strings, groups, gran, lat_off, lon_off


def _dense(v):
    ids = lats = lons = kv = None
    for fn, _, x in fields(v):
        if fn == 1:
            ids = np.cumsum(zigzag(packed(x)))
        elif fn == 8:
            lats = np.cumsum(zigzag(packed(x)))
        elif fn == 9:
            lons = np.cumsum(zigzag(packed(x)))
        elif fn == 10:
            kv = packed(x).astype(np.int64)
    return ids, lats, lons, kv


def _coord(raw_val, off, gran):
    return (off + gran * raw_val) * 1e-9


def read_places(path, report=None):
    """[(name, kind, lat, lon)] for every named or kind-tagged node and way in the extract."""
    rep = report if report is not None else {}
    out, way_first = [], {}          # node id -> [(name, kind)] for ways placed at their first corner
    nodes = 0
    with open(path, "rb") as f:
        for raw in blocks(f):
            strings, groups, gran, lat_off, lon_off = _block_parts(raw)
            for g in groups:
                for fn, _, v in fields(g):
                    if fn == 2:                                  # dense nodes
                        ids, lats, lons, kv = _dense(v)
                        if ids is None or kv is None or not len(kv):
                            if ids is not None:
                                nodes += len(ids)
                            continue
                        nodes += len(ids)
                        zeros = np.flatnonzero(kv == 0)
                        starts = np.r_[0, zeros[:-1] + 1]
                        tagged = np.flatnonzero(zeros - starts > 0)
                        for i in tagged:
                            seg = kv[starts[i]:zeros[i]]
                            tags = {strings[seg[j]]: strings[seg[j + 1]] for j in range(0, len(seg) - 1, 2)}
                            kind = place_kind(tags)
                            if kind:
                                out.append((tags.get("name", ""), kind, _coord(int(lats[i]), lat_off, gran),
                                            _coord(int(lons[i]), lon_off, gran)))
                    elif fn == 1:                                # a plain node
                        nid, keys, vals, lat, lon = 0, [], [], 0, 0
                        for f2, _, x in fields(v):
                            if f2 == 1:
                                nid = zigzag1(x)
                            elif f2 == 2:
                                keys = small(x)
                            elif f2 == 3:
                                vals = small(x)
                            elif f2 == 8:
                                lat = zigzag1(x)
                            elif f2 == 9:
                                lon = zigzag1(x)
                        nodes += 1
                        tags = {strings[k]: strings[w] for k, w in zip(keys, vals)}
                        kind = place_kind(tags)
                        if kind:
                            out.append((tags.get("name", ""), kind, _coord(lat, lat_off, gran),
                                        _coord(lon, lon_off, gran)))
                    elif fn == 3:                                # a way
                        keys = vals = refs = None
                        for f2, _, x in fields(v):
                            if f2 == 2:
                                keys = small(x)
                            elif f2 == 3:
                                vals = small(x)
                            elif f2 == 8:
                                refs = x
                        if not keys or refs is None:
                            continue
                        tags = {strings[k]: strings[w] for k, w in zip(keys, vals)}
                        kind = place_kind(tags)
                        if kind and len(refs):
                            first, _ = _varint(refs, 0)
                            way_first.setdefault(zigzag1(first), []).append((tags.get("name", ""), kind))
    rep.update(nodes=nodes, tagged=len(out), ways=sum(len(v) for v in way_first.values()))
    if way_first:
        want = np.sort(np.fromiter(way_first.keys(), np.int64))
        with open(path, "rb") as f:
            for raw in blocks(f):
                strings, groups, gran, lat_off, lon_off = _block_parts(raw)
                for g in groups:
                    for fn, _, v in fields(g):
                        if fn == 2:
                            ids, lats, lons, _ = _dense(v)
                            if ids is None:
                                continue
                            hit = np.flatnonzero(np.isin(ids, want))
                            for i in hit:
                                for name, kind in way_first.get(int(ids[i]), ()):
                                    out.append((name, kind, _coord(int(lats[i]), lat_off, gran),
                                                _coord(int(lons[i]), lon_off, gran)))
                        elif fn == 1:
                            nid, lat, lon = 0, 0, 0
                            for f2, _, x in fields(v):
                                if f2 == 1:
                                    nid = zigzag1(x)
                                elif f2 == 8:
                                    lat = zigzag1(x)
                                elif f2 == 9:
                                    lon = zigzag1(x)
                            for name, kind in way_first.get(nid, ()):
                                out.append((name, kind, _coord(lat, lat_off, gran), _coord(lon, lon_off, gran)))
    rep["places"] = len(out)
    return out
