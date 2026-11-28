from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..gazetteer import PLACES
from ..models import Parish
from ..schemas import PlaceSuggestion

router = APIRouter(prefix="/api", tags=["places"])


@router.get("/places", response_model=list[PlaceSuggestion])
def places(q: str = "", db: Session = Depends(get_db)):
    needle = q.strip().lower()
    suggestions: list[PlaceSuggestion] = []

    for place in PLACES:
        if not needle or needle in place.label.lower() or needle in place.subtitle.lower():
            suggestions.append(
                PlaceSuggestion(
                    label=place.label,
                    subtitle=place.subtitle,
                    lat=place.lat,
                    lon=place.lon,
                    type=place.kind,
                )
            )

    if needle:
        cities = db.execute(
            select(Parish.city, Parish.state).where(Parish.city.is_not(None)).distinct()
        ).all()
        seen_cities: set[str] = set()
        for city, state in cities:
            label = f"{city}, {state}" if state else city
            if city.lower() in seen_cities:
                continue
            if needle in label.lower():
                seen_cities.add(city.lower())
                row = db.execute(
                    select(Parish.latitude, Parish.longitude)
                    .where(Parish.city == city)
                    .limit(1)
                ).one()
                suggestions.append(
                    PlaceSuggestion(
                        label=label,
                        subtitle="Parish community",
                        lat=row.latitude,
                        lon=row.longitude,
                        type="city",
                    )
                )

        parishes = db.scalars(
            select(Parish).where(Parish.name.ilike(f"%{needle}%")).limit(10)
        ).all()
        for parish in parishes:
            suggestions.append(
                PlaceSuggestion(
                    label=parish.name,
                    subtitle=parish.address or parish.city or "",
                    lat=parish.latitude,
                    lon=parish.longitude,
                    type="parish",
                )
            )

    return suggestions[:15]
