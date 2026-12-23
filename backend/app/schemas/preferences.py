from datetime import date, datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from ..models.scheduling import AvailabilityStatus


class UserPreferencesResponse(BaseModel):
    # Google Calendar formatting
    gcal_title_template: str
    gcal_include_role: bool
    gcal_include_shift_name: bool
    gcal_include_restaurant_name: bool
    gcal_include_hours: bool
    gcal_include_coworkers: bool
    gcal_include_address: bool
    gcal_reminder_minutes: Optional[int] = None

    # UI defaults
    default_schedule_scope: str
    default_team_view_mode: str
    default_start_tab: int

    # Recurring availability template behavior
    auto_fill_availability_from_template: bool
    use_template_as_solver_fallback: bool

    # Granular notification toggles
    notify_schedule_published: bool
    notify_shift_changes: bool
    notify_giveaways: bool
    notify_leaves: bool
    notify_availability_reminders: bool
    notify_announcements: bool
    notify_attendance: bool

    # Solver personal preferences
    prefer_longer_shifts: bool
    prefer_role_order: bool
    preferred_role_ids: List[int] = Field(default_factory=list)

    # Computed metadata for UI
    max_shift_duration_hours: float = 8.0
    assigned_roles: List[Dict[str, Any]] = Field(default_factory=list)
    available_gcal_placeholders: List[Dict[str, str]] = Field(default_factory=list)
    gcal_preview_title: str = ""
    gcal_preview_description: str = ""
    updated_at: Optional[datetime] = None


class UserPreferencesUpdate(BaseModel):
    gcal_title_template: Optional[str] = Field(default=None, max_length=120)
    gcal_include_role: Optional[bool] = None
    gcal_include_shift_name: Optional[bool] = None
    gcal_include_restaurant_name: Optional[bool] = None
    gcal_include_hours: Optional[bool] = None
    gcal_include_coworkers: Optional[bool] = None
    gcal_include_address: Optional[bool] = None
    gcal_reminder_minutes: Optional[int] = None

    default_schedule_scope: Optional[str] = None
    default_team_view_mode: Optional[str] = None
    default_start_tab: Optional[int] = None

    auto_fill_availability_from_template: Optional[bool] = None
    use_template_as_solver_fallback: Optional[bool] = None

    notify_schedule_published: Optional[bool] = None
    notify_shift_changes: Optional[bool] = None
    notify_giveaways: Optional[bool] = None
    notify_leaves: Optional[bool] = None
    notify_availability_reminders: Optional[bool] = None
    notify_announcements: Optional[bool] = None
    notify_attendance: Optional[bool] = None

    prefer_longer_shifts: Optional[bool] = None
    prefer_role_order: Optional[bool] = None
    preferred_role_ids: Optional[List[int]] = None

    @field_validator("gcal_title_template")
    @classmethod
    def validate_title_template(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) > 120:
            raise ValueError("Szablon tytułu może mieć maksymalnie 120 znaków.")
        return cleaned

    @field_validator("default_schedule_scope")
    @classmethod
    def validate_schedule_scope(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if v not in {"my", "team"}:
            raise ValueError("default_schedule_scope musi mieć wartość 'my' lub 'team'.")
        return v

    @field_validator("default_team_view_mode")
    @classmethod
    def validate_team_view_mode(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if v not in {"grid", "list"}:
            raise ValueError("default_team_view_mode musi mieć wartość 'grid' lub 'list'.")
        return v

    @field_validator("default_start_tab")
    @classmethod
    def validate_start_tab(cls, v: Optional[int]) -> Optional[int]:
        if v is None:
            return None
        if not (0 <= v <= 4):
            raise ValueError("default_start_tab musi być w zakresie 0..4.")
        return v

    @field_validator("gcal_reminder_minutes")
    @classmethod
    def validate_reminder_minutes(cls, v: Optional[int]) -> Optional[int]:
        if v is None:
            return None
        if not (0 <= v <= 10080):
            raise ValueError("gcal_reminder_minutes musi być w zakresie 0..10080 (do 7 dni).")
        return v


class RecurringAvailabilityItem(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    shift_def_id: int
    status: AvailabilityStatus


class RecurringAvailabilityBulkUpdate(BaseModel):
    items: List[RecurringAvailabilityItem] = Field(default_factory=list)


class RecurringAvailabilityApplyRequest(BaseModel):
    start_date: date
    end_date: date
    overwrite_existing: bool = False
