"""Deterministic shared-drive search. Times are seconds from local midnight, distances metres."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations, pairwise
from math import ceil, floor, hypot, isfinite
from statistics import mean


@dataclass(frozen=True)
class Rules:
    weights: tuple = (.30, .30, .20, .10, .10)
    wait: int = 12 * 60
    spread: int = 25 * 60
    extra: int = 15 * 60
    extra_m: int = 4000
    proximity: int = 8000
    tolerance: int = 35
    dwell: int = 30
    min_saving: float = .05
    pool: int = 8
    size: int = 3

    def __post_init__(self):
        if (len(self.weights) != 5 or not all(isfinite(x) and x >= 0 for x in self.weights)
                or abs(sum(self.weights) - 1) > 1e-6 or not 0 <= self.min_saving < 1
                or not 2 <= self.size <= 4 or not self.size <= self.pool <= 10
                or min(self.wait, self.spread, self.proximity, self.tolerance) <= 0
                or min(self.extra, self.extra_m, self.dwell) < 0):
            raise ValueError("Invalid matching limits or weights")


@dataclass(frozen=True)
class Rider:
    trip: str
    uid: str
    request: str
    name: str
    origin: str
    destination: str
    start: tuple
    end: tuple
    target: int
    extra: int
    earliest: int = 0
    max_ride: int = 86400


@dataclass(frozen=True)
class Shift:
    morning: bool
    opens: int
    closes: int
    seats: int
    start: tuple | None = None  # optional (label, point)
    end: tuple | None = None


def samples(line, tolerance):
    """Weighted midpoints on a local Noida metric projection, indexed in tolerance-sized cells."""
    grid = defaultdict(list)
    points = []
    for (x, y), (u, v) in pairwise(line):
        dx, dy = (u-x)*97800, (v-y)*110900
        length = hypot(dx, dy)
        if not length:
            continue
        count = ceil(length / min(20, tolerance / 2))
        for i in range(count):
            f = (i + .5)/count
            px, py = x*97800 + dx*f, y*110900 + dy*f
            point = (px, py, dx/length, dy/length, length/count)
            points.append(point)
            grid[floor(px/tolerance), floor(py/tolerance)].append(point)
    return points, grid


def _covered(points, grid, radius):
    total = covered = 0
    for x, y, dx, dy, length in points:
        total += length
        i, j = floor(x/radius), floor(y/radius)
        if any(dx*ux + dy*uy >= .70710678 and (x-u)**2 + (y-v)**2 <= radius**2
               for a in (i-1, i, i+1) for b in (j-1, j, j+1)
               for u, v, ux, uy, _ in grid.get((a, b), ())):
            covered += length
    return covered/total if total else 0


def overlap(a, b, radius):
    return (_covered(a[0], b[1], radius) + _covered(b[0], a[1], radius))/2


@lru_cache(maxsize=3)
def orders(n):
    # Even indices pick up, odd indices drop off. Never run empty between passengers.
    def visit(path, seated):
        if len(path) == 2*n:
            yield path
        elif seated or not path:
            for i in range(2*n):
                if i not in path and (i % 2 == 0 or i-1 in path):
                    yield from visit(path+(i,), seated + (1 if i % 2 == 0 else -1))
    return tuple(visit((), 0))


def clock(seconds):
    m = round(seconds/60)
    return f"{m//60:02}:{m%60:02}"


def schedule(group, shift, rules, order, legs, solos, *, preview=False):
    """Intersect allowable departure intervals after subtracting each stop's offset."""
    lo, hi = shift.opens, shift.closes
    earliest = lo
    offsets, picked, riders = {}, {}, {}
    elapsed = distance = driving = 0
    for j, (duration, meters) in zip(order, [(0, 0), *legs], strict=True):
        driving += duration
        elapsed += duration
        distance += meters
        offsets[j] = elapsed
        if j < 0:
            continue
        r = group[j//2]
        if j % 2 == 0:
            picked[r] = elapsed, distance
            earliest = max(earliest, (r.earliest if shift.morning else r.target) - elapsed)
            if shift.morning:
                lo = max(lo, r.earliest - elapsed)
            else:
                lo = max(lo, r.target - elapsed)
                hi = min(hi, r.target + rules.wait - elapsed)
        else:
            if shift.morning:
                lo = max(lo, r.target - rules.wait - elapsed)
                hi = min(hi, r.target - elapsed)
            start, base = picked[r]
            ride, meters = elapsed-start, distance-base
            extra = max(0, ride - solos[r]["duration"])
            added = max(0, meters - solos[r]["distance"])
            if not preview and (extra > min(r.extra, rules.extra) or added > rules.extra_m or ride > r.max_ride):
                return None, "detour"
            riders[r] = (start, elapsed, ride, meters, extra, added)
        elapsed += rules.dwell
    hi = min(hi, shift.closes - elapsed)
    if preview:
        # Keep the driver's window and passenger readiness binding. Prefer on-time arrivals.
        latest = floor(shift.closes - elapsed)
        if ceil(earliest) > latest:
            return None, "driver window"
        lo = hi = max(ceil(earliest), floor(hi)) if shift.morning else ceil(earliest)
    if ceil(lo) > floor(hi):
        return None, "time window"
    if not preview and distance > (1-rules.min_saving) * sum(solos[r]["distance"] for r in group):
        return None, "distance saving"
    departure = floor(hi) if shift.morning else ceil(lo)
    return (departure, offsets, riders, elapsed, driving, distance), None


def changes(group, shift, rules, metrics):
    departure, _, timings, *_ = metrics
    result = {}
    for r in group:
        pickup, drop, ride, _, extra, added = timings[r]
        diff = departure + (drop if shift.morning else pickup) - r.target
        wait = -diff if shift.morning else diff
        notes = []
        cap = min(r.extra, rules.extra)
        if extra > cap:
            notes.append(f"Detour +{ceil(extra)/60:.2f} min (limit {cap/60:g} min)")
        if added > rules.extra_m:
            notes.append(f"Extra distance {added/1000:.2f} km (limit {rules.extra_m/1000:g} km)")
        if ride > r.max_ride:
            notes.append(f"Ride {ceil(ride/60)} min (limit {r.max_ride/60:g} min)")
        if wait > rules.wait:
            label = "Early arrival" if shift.morning else "Pickup wait"
            notes.append(f"{label} {ceil(wait/60)} min (limit {rules.wait/60:g} min)")
        if shift.morning and diff > 0:
            notes.append(f"Arrival {clock(departure+drop)} IST, {ceil(diff/60)} min after {clock(r.target)} deadline")
        if notes:
            result[r.trip] = notes
    return result


def manual_preview(group, shift, rules, roads, solos, anchors, matrix, pairs):
    """Use only for an explicit selection that fell outside the ranked search."""
    stops = dict(anchors)
    for i, r in enumerate(group):
        stops[2*i], stops[2*i+1] = (r.origin, r.start), (r.destination, r.end)
    def evaluate(order, legs):
        metrics, _ = schedule(group, shift, rules, order, legs, solos, preview=True)
        if metrics is None:
            return None
        revisions = changes(group, shift, rules, metrics)
        cost = len(revisions), sum(map(len, revisions.values())), metrics[4], metrics[5], order
        return cost, metrics, revisions

    candidates = []
    for path in orders(len(group)):
        order = ((-1,) if shift.start else ()) + path + ((-2,) if shift.end else ())
        points = tuple(stops[j][1] for j in order)
        legs = [matrix.get(key) for key in pairwise(points)]
        if None not in legs:
            estimate = evaluate(order, legs)
            candidates.append((estimate[0] if estimate else (99, 0, 0, 0, order), points))
    best = None
    failure = "road access"
    # Matrix legs are estimates only. Verify via points before quoting or accepting.
    for i, (estimate, points) in enumerate(sorted(candidates)):
        if best and i >= 6 and (best[0][0] == 0 or estimate[0] > 0):
            break
        order = estimate[-1]
        route = roads.route(points)
        if not route:
            continue
        exact = evaluate(order, route["legs"])
        if exact is None:
            failure = "driver window"
            continue
        if not best or exact[0] < best[0]:
            best = (*exact, route)
    if not best:
        return None, failure
    cost, metrics, revisions, route = best
    spread = max(r.target for r in group) - min(r.target for r in group)
    option = summarize(group, shift, rules, cost[-1], stops, solos, route, metrics, pairs, spread)
    option["revisions"] = revisions
    option["manual_only"] = True
    return option, None


def optimize(riders, shift, rules, roads, *, manual=False):
    """roads supplies exact routes plus a directed duration/distance matrix. No shared caches."""
    if len(riders) < 2 or shift.seats < 2:
        return [], {}
    solos, traces = {}, {}
    for r in riders:
        path = roads.route((r.start, r.end))
        if path:
            solos[r] = path
            traces[r] = samples(path["geometry"]["coordinates"], rules.tolerance)
    if manual and len(solos) != len(riders):
        return [], {"road access": 1}
    riders = list(solos)
    if len(riders) < 2:
        return [], {"road access": 1}
    anchors = {i: x for i, x in [(-1, shift.start), (-2, shift.end)] if x}
    matrix = roads.table([p for r in riders for p in (r.start, r.end)] + [a[1] for a in anchors.values()])
    pairs = {}
    for a, b in combinations(riders, 2):
        paths = [matrix.get(key) for key in ((a.start, b.start), (b.start, a.start))]
        proximity = min((p[1] for p in paths if p), default=rules.proximity)
        pairs[a, b] = (overlap(traces[a], traces[b], rules.tolerance), max(0, 1-proximity/rules.proximity))

    options, failures = [], defaultdict(int)
    for size in range(min(shift.seats, rules.size, len(riders)), 1, -1):
        if manual and size != len(riders):
            continue
        for group in combinations(riders, size):
            spread = max(r.target for r in group) - min(r.target for r in group)
            if spread > rules.spread:
                failures["incompatible times"] += 1
                continue
            stops = {**anchors}
            for i, r in enumerate(group):
                stops[2*i], stops[2*i+1] = (r.origin, r.start), (r.destination, r.end)
            viable = []
            reasons = set()
            for path in orders(size):
                order = ((-1,) if shift.start else ()) + path + ((-2,) if shift.end else ())
                points = tuple(stops[j][1] for j in order)
                legs = [matrix.get(key) for key in pairwise(points)]
                if None in legs:
                    reasons.add("road access")
                    continue
                metrics, why = schedule(group, shift, rules, order, legs, solos)
                if why:
                    reasons.add(why)
                else:
                    viable.append((metrics[4], metrics[5], order, points))
            # Verify the best matrix orders as complete OSRM routes, including via-point restrictions.
            best = None
            for _, _, order, points in sorted(viable)[:4]:
                route = roads.route(points)
                if not route:
                    reasons.add("road access")
                    continue
                metrics, why = schedule(group, shift, rules, order, route["legs"], solos)
                if why:
                    reasons.add(why)
                    continue
                cost = (metrics[4], metrics[5], order)
                if not best or cost < best[0]:
                    best = cost, route, metrics
            if not best:
                for why in reasons:
                    failures[why] += 1
                continue
            (_, _, order), route, metrics = best
            options.append(summarize(group, shift, rules, order, stops, solos, route, metrics, pairs, spread))
    if manual and not options and len(riders) <= min(shift.seats, rules.size):
        option, why = manual_preview(riders, shift, rules, roads, solos, anchors, matrix, pairs)
        if option:
            options.append(option)
        else:
            failures[why] += 1
    options.sort(key=lambda o: (-len(o["riders"]), -o["score"], o["driving_s"], o["distance_m"], o["trips"]))
    return options, dict(failures)


def summarize(group, shift, rules, order, stops, solos, route, metrics, pairs, spread):
    start, offsets, timings, elapsed, driving, distance = metrics
    itinerary, result, detour, waits = [], [], [], []
    for j in order:
        label, (lat, lng) = stops[j]
        r = group[j//2] if j >= 0 else None
        kind = "start" if j == -1 else "end" if j == -2 else "dropoff" if j % 2 else "pickup"
        itinerary.append(dict(type=kind, label=label, name=r.name if r else "Driver", lat=lat, lng=lng,
                              trip=r.trip if r else None, eta=clock(start+offsets[j])))
        if kind != "pickup":
            continue
        pickup, drop, ride, meters, extra, added = timings[r]
        wait = max(0, r.target-start-drop if shift.morning else start+pickup-r.target)
        waits.append(wait)
        detour.append(extra / max(1, min(r.extra, rules.extra)))
        result.append(dict(name=r.name, trip=r.trip, origin=r.origin, destination=r.destination,
                           pickup=clock(start+pickup), arrival=clock(start+drop), wait_s=round(wait, 1),
                           ride_s=round(ride, 1), ride_m=round(meters, 1), extra_s=round(extra, 1),
                           extra_m=round(added, 1), solo_s=solos[r]["duration"], solo_m=solos[r]["distance"]))
    stats = [pairs[x] for x in combinations(group, 2)]
    components = [1-spread/rules.spread, mean(p[0] for p in stats), 1-mean(detour),
                  mean(p[1] for p in stats), 1-mean(waits)/rules.wait]
    components = [max(0, min(1, x)) for x in components]
    score = round(100*sum(x*w for x, w in zip(components, rules.weights)), 2)
    saving = sum(solos[r]["distance"] for r in group)-distance
    timing = (f"Office times are within {spread/60:g} minutes." if spread else
              f"Everyone shares the same {clock(group[0].target)} {'arrival deadline' if shift.morning else 'departure time'}.")
    reason = (f"{timing} Routes overlap by {components[1]:.0%} in the same direction. "
              f"The longest detour adds {max(x['extra_s'] for x in result)/60:.1f} min. "
              f"Distance vs separate rides: {-saving/1000:+.2f} km.")
    return dict(trips=sorted(r.trip for r in group), riders=result, stops=itinerary, score=score,
                components=dict(zip("TRDPW", (round(x, 5) for x in components))),
                weights=dict(zip("TRDPW", rules.weights)), reason=reason, capacity=shift.seats,
                legs=route["legs"], geometry=route["geometry"], driving_s=round(driving, 1), duration_s=round(elapsed, 1),
                start_s=start, finish_s=ceil(start+elapsed), distance_m=round(distance, 1),
                saving_m=round(saving, 1), source="osrm")
