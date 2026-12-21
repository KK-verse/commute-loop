"""Demo rates in paise. All monetary allocation and rounding happens on the server."""
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Charge = Annotated[int, Field(strict=True, ge=0, le=100000)]


class Rates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: Charge = 3000
    km: Charge = 1500
    minute: Charge = 100
    minimum: Charge = 5000
    extra: Charge = 0
    payout_percent: int | None = Field(default=None, strict=True, ge=0, le=100)
    km_l: float = Field(default=15, ge=1, le=100)
    kg_l: float = Field(default=2.3, ge=0, le=10)


def money(x):
    return int(Decimal(x).to_integral_value(rounding=ROUND_HALF_UP))


def variable(rate, distance, seconds):
    if not all(isfinite(x) and x >= 0 for x in (distance, seconds)):
        raise ValueError("Invalid route")
    return Decimal(str(distance))*rate.km/1000 + Decimal(str(seconds))*rate.minute/60


def solo(rate, distance, seconds):
    if distance <= 0 or seconds <= 0:
        raise ValueError("A positive road journey is required")
    return max(rate.minimum, rate.base + rate.extra + money(variable(rate, distance, seconds)))


def allocate(total, weights):
    """Largest remainder, with ties in input order."""
    denom = sum(weights)
    if not denom:
        if total:
            raise ValueError("Empty allocation")
        return [0]*len(weights)
    exact = [Decimal(total)*w/denom for w in weights]
    shares = [int(x) for x in exact]
    for i in sorted(range(len(weights)), key=lambda i: shares[i]-exact[i])[:total-sum(shares)]:
        shares[i] += 1
    return shares


def quote(option, rate):
    people = {r["trip"]:r for r in option["riders"]}
    if not people or len(people) != len(option["riders"]):
        raise ValueError("Invalid passengers")
    legs = option["legs"]
    if sum(x[1] for x in legs) <= 0 or sum(x[0] for x in legs) <= 0:
        raise ValueError("No road journey")
    weights = [variable(rate, m, s) for s, m in legs]
    motion = money(sum(weights))
    total = max(rate.minimum, rate.base + rate.extra + motion)
    joint = total-motion
    occupied, costs = set(), dict.fromkeys(people, Decimal(0))
    segments = []
    for stop, cost in zip(option["stops"][:-1], allocate(motion, weights), strict=True):
        if stop["type"] == "pickup":
            occupied.add(stop["trip"])
        elif stop["type"] == "dropoff":
            occupied.remove(stop["trip"])
        if occupied:
            for pid in occupied:
                costs[pid] += Decimal(cost)/len(occupied)
        else:
            joint += cost
        segments.append({"cost":cost,"onboard":len(occupied)})
    for pid in costs:
        costs[pid] += Decimal(joint)/len(people)
    for rider, share in zip(people.values(), allocate(total, list(costs.values()))):
        direct = solo(rate, rider["solo_m"], rider["solo_s"])
        saving = direct-share
        rider.update(solo_paise=direct, share=share, saving=saving,
                     percent=round(100*saving/direct, 2) if direct else None)
    payout = rate.payout_percent
    option.update(gross=total, joint=joint, segments=segments, rates=rate.model_dump(),
                  payout=None if payout is None else money(Decimal(total)*payout/100))
    return option


def current(db):
    from .models import Pricing
    row = db.get(Pricing, 1)
    return Rates(**row.settings) if row else Rates()
