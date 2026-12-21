from datetime import date
from types import SimpleNamespace

import pytest
from app.fares import Rates, quote, solo



def sample(n=3):
    return {"riders":[dict(trip=i, solo_m=1000, solo_s=60) for i in range(n)],
            "stops":[dict(type=k,trip=i) for k in ("pickup","dropoff") for i in range(n)],
            "legs":[(0,0)]*(n-1)+[(60,1000)]+[(0,0)]*(n-1)}


def test_solo_and_minimum():
    assert solo(Rates(),1000,60)==5000
    assert solo(Rates(extra=100),2000,120)==6300
    assert solo(Rates(minute=0),2000,120)==6000
    assert solo(Rates(minimum=0,base=0,minute=0,km=1),500,60)==1


@pytest.mark.parametrize("distance,duration",[(0,0),(0,4),(-2,3),(1,0),(1,-1),(float("nan"),3)])
def test_invalid(distance,duration):
    with pytest.raises(ValueError):
        solo(Rates(),distance,duration)


@pytest.mark.parametrize("n",[1,2,3])
def test_identical_routes(n):
    q=quote(sample(n),Rates(payout_percent=80))
    assert q["gross"]==5000 and q["payout"]==4000
    shares=[r["share"] for r in q["riders"]]
    assert sum(shares)==5000 and max(shares)-min(shares)<=1
    assert q==quote(sample(n),Rates(payout_percent=80))
    assert all(r["saving"]==5000-r["share"] and r["percent"]==round(r["saving"]/50,2) for r in q["riders"])


def test_segment_occupancy_and_reposition():
    from app.routers.analytics import totals
    q=sample(2)
    q["stops"].insert(0,dict(type="start"))
    q["stops"].append(dict(type="end"))
    q["legs"]=[(60,m) for m in (1000,1000,2000,3000,1000)]
    quote(q,Rates(base=0,minimum=0,km=1000,minute=0))
    assert q["joint"]==2000 and q["gross"]==8000
    assert [r["share"] for r in q["riders"]]==[3000,5000]
    assert q["riders"][1]["saving"]==-4000
    q.update(distance_m=8000,capacity=3)
    impact=totals([q],Rates(km_l=12,kg_l=2))
    assert impact["km"]==-6 and impact["litres"]==-.5 and impact["kg"]==-1


def test_invalid_rates_and_free():
    for key in ("km","base","minute","extra","minimum","payout_percent","km_l","kg_l"):
        with pytest.raises(ValueError):
            Rates(**{key:-1})
    q=quote(sample(),Rates(base=0,minimum=0,km=0,minute=0))
    assert q["gross"]==0 and q["riders"][0]["percent"] is None


def test_recurring_cost_windows():
    from app.routers.analytics import period, scheduled
    p=SimpleNamespace(start_date=date(2024,1,1),end_date=None,weekdays=list(range(5)))
    for month,days in [(1,23),(2,21),(3,21),(4,22)]:
        assert scheduled(p,*period(date(2024,month,4),"month"),set())==days
    p.weekdays=[0,2,4]
    assert scheduled(p,*period(date(2024,2,7),"week"),{date(2024,2,9)})==2
