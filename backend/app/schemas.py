from datetime import date, time
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from .pilot import OFFICES, PICKUPS, POLYGONS, covers, distance_m, supports_pickup, validate_location


class OtpRequest(BaseModel):
    phone: str
    purpose: Literal["register", "login"]


class RegisterIn(BaseModel):
    phone: str
    otp: str = Field(min_length=6, max_length=6)
    full_name: str = Field(min_length=2, max_length=120)
    role: Literal["commuter", "driver"]
    email: EmailStr | None = None


class LoginIn(BaseModel):
    phone: str
    otp: str = Field(min_length=6, max_length=6)


class LocationIn(BaseModel):
    label: str = Field(min_length=2, max_length=160)
    address: str = Field(min_length=2, max_length=400)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    place_id: str | None = None
    pickup_label: str | None = None
    pickup_latitude: float | None = Field(default=None, ge=-90, le=90)
    pickup_longitude: float | None = Field(default=None, ge=-180, le=180)
    confirmed: bool = False
    accuracy_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    geocode_source: Literal["noida", "manual", "demo"] = "manual"


class RoutePointIn(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RoutePreviewIn(BaseModel):
    # Always submit residential first. The server reverses the query for the ride home.
    origin: RoutePointIn
    destination: RoutePointIn
    pickup_zone: str | None = None
    direction: Literal["outbound", "return"] = "outbound"
    approved_host: str | None = None
    fare_days: list[int] | None = Field(default=None, max_length=7)

    @model_validator(mode="after")
    def pilot_only(self):
        home = (self.origin.latitude, self.origin.longitude)
        office = (self.destination.latitude, self.destination.longitude)
        zones = [self.pickup_zone] if self.pickup_zone is not None else PICKUPS
        if not any(supports_pickup(home, zone) for zone in zones):
            raise ValueError("Choose a pickup inside the selected Noida service area.")
        if not covers(office, POLYGONS["Noida"]) or not any(
                distance_m(office, p["point"]) <= 1 for p in OFFICES.values()):
            raise ValueError("Choose a listed Noida office.")
        return self


class CommuterDetails(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr | None = None
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    preferred_vehicle: Literal["any", "bike", "auto", "taxi"] = "any"
    max_extra_minutes: int = Field(default=15, ge=0, le=90)
    prefers_fixed_group: bool = False
    accepts_alternative_matches: bool = True


class CommuterOnboardingIn(CommuterDetails):
    preserve_bookings: bool = False
    expected_request: str | None = None
    expected_update: str | None = None
    city: Literal["Noida"]
    home: LocationIn
    office: LocationIn
    arrival_time: time                       # office arrival deadline
    departure_time: time                    # same-day return departure
    working_days: list[int] = Field(min_length=1, max_length=7)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def check_commute(self):
        if self.arrival_time.tzinfo or self.departure_time.tzinfo or self.departure_time <= self.arrival_time:
            raise ValueError("Enter local office times with return departure after arrival.")
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValueError("The last travel day must follow the start date.")
        validate_location(self.home, PICKUPS)
        validate_location(self.office, OFFICES)
        return self

    @field_validator("working_days")
    @classmethod
    def _days(cls, v):
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("Days must be 0 (Monday) to 6 (Sunday).")
        return sorted(set(v))


class VehicleIn(BaseModel):
    registration_number: str = Field(min_length=6, max_length=20)
    category: Literal["bike", "auto", "taxi"]
    model: str | None = None
    permitted_passenger_capacity: int = Field(ge=1, le=8)
    insurance_provider: str | None = None
    insurance_policy_number: str | None = None
    insurance_expiry: date | None = None
    permit_number: str | None = None


class DriverOnboardingIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr | None = None
    city: Literal["Noida"]
    licence_number: str = Field(min_length=6, max_length=32)
    licence_expiry: date | None = None
    vehicle: VehicleIn
    service_areas: list[str] = Field(min_length=1)
    available_days: list[int] = Field(min_length=1)
    morning_start: time | None = None
    morning_end: time | None = None
    evening_start: time | None = None
    evening_end: time | None = None

    @field_validator("service_areas")
    @classmethod
    def pilot_areas(cls, areas):
        if any(a not in PICKUPS and a not in OFFICES for a in areas):
            raise ValueError("Choose service areas from the Noida pilot list.")
        return list(dict.fromkeys(areas))


class VerificationDecision(BaseModel):
    decision: Literal["approved", "rejected", "suspended", "pending"]
    note: str | None = Field(default=None, max_length=500)


class SkipIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)
