from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone

from .models import AvailabilityException, WeeklyCapacityOverride


@dataclass(frozen=True, order=True)
class AvailabilityWindow:
    """An available interval represented by timezone-aware UTC instants."""

    start_at: datetime
    end_at: datetime

    @property
    def duration_hours(self) -> Decimal:
        seconds = Decimal(str((self.end_at - self.start_at).total_seconds()))
        return seconds / Decimal('3600')


def _monday(week_start: date) -> date:
    if week_start.weekday() != 0:
        raise ValueError('week_start must be a Monday.')
    return week_start


def get_capacity_hours(intern, week_start: date) -> Decimal:
    """Return this week's declared capacity, bounded by the policy maximum."""
    _monday(week_start)
    policy_max = Decimal(str(settings.INTERN_MAX_WEEKLY_CAPACITY_HOURS))
    override = WeeklyCapacityOverride.objects.filter(intern=intern, week_start=week_start).first()
    declared = override.maximum_hours if override else intern.default_weekly_capacity
    return min(Decimal(declared), policy_max)


def get_committed_hours(intern, week_start: date) -> Decimal:
    """Sum reserved weekly hours; stale offers stop reserving even before cleanup runs."""
    from assignments.models import AssignmentWeeklyHours, TaskAssignment

    total = AssignmentWeeklyHours.objects.filter(
        assignment__intern=intern,
        week_start=week_start,
    ).filter(
        Q(assignment__status__in=(TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS,
                                  TaskAssignment.Status.COMPLETED))
        | Q(assignment__status=TaskAssignment.Status.OFFERED, assignment__offer_expires_at__gt=timezone.now())
    ).aggregate(total=Sum('hours'))['total']
    return total or Decimal('0')


def get_remaining_capacity_hours(intern, week_start: date, committed_hours: Decimal | None = None) -> Decimal:
    """Return nonnegative free capacity after current commitments are accounted for."""
    if committed_hours is None:
        committed_hours = get_committed_hours(intern, week_start)
    remaining = get_capacity_hours(intern, week_start) - Decimal(committed_hours)
    return max(Decimal('0'), remaining)


def _subtract(window: AvailabilityWindow, unavailable: list[AvailabilityException]) -> list[AvailabilityWindow]:
    pieces = [window]
    for exception in unavailable:
        next_pieces = []
        for piece in pieces:
            if exception.end_at <= piece.start_at or exception.start_at >= piece.end_at:
                next_pieces.append(piece)
                continue
            if exception.start_at > piece.start_at:
                next_pieces.append(AvailabilityWindow(piece.start_at, exception.start_at))
            if exception.end_at < piece.end_at:
                next_pieces.append(AvailabilityWindow(exception.end_at, piece.end_at))
        pieces = next_pieces
    return pieces


def _merge(windows: list[AvailabilityWindow]) -> list[AvailabilityWindow]:
    merged: list[AvailabilityWindow] = []
    for window in sorted(windows):
        if not merged or window.start_at > merged[-1].end_at:
            merged.append(window)
        elif window.end_at > merged[-1].end_at:
            merged[-1] = AvailabilityWindow(merged[-1].start_at, window.end_at)
    return merged


def get_availability_windows(intern, week_start: date) -> list[AvailabilityWindow]:
    """Expand local recurring slots, apply date exceptions, and return merged UTC blocks.

    Slot weekdays and wall-clock times are interpreted in the intern's IANA timezone.
    Exceptions are stored as timezone-aware instants and clipped to the local Monday-starting week.
    """
    _monday(week_start)
    local_tz = ZoneInfo(intern.timezone)
    week_end = week_start + timedelta(days=7)
    week_start_utc = datetime.combine(week_start, time.min, tzinfo=local_tz).astimezone(datetime_timezone.utc)
    week_end_utc = datetime.combine(week_end, time.min, tzinfo=local_tz).astimezone(datetime_timezone.utc)

    last_day = week_end - timedelta(days=1)
    slots = intern.availability_slots.filter(is_active=True).filter(
        Q(effective_from__isnull=True) | Q(effective_from__lte=last_day),
    ).filter(
        Q(effective_until__isnull=True) | Q(effective_until__gte=week_start),
    )
    windows: list[AvailabilityWindow] = []
    for slot in slots:
        slot_date = week_start + timedelta(days=slot.weekday)
        if slot.effective_from and slot_date < slot.effective_from:
            continue
        if slot.effective_until and slot_date > slot.effective_until:
            continue
        start_local = datetime.combine(slot_date, slot.start_time, tzinfo=local_tz)
        end_local = datetime.combine(slot_date, slot.end_time, tzinfo=local_tz)
        windows.append(AvailabilityWindow(
            start_local.astimezone(datetime_timezone.utc),
            end_local.astimezone(datetime_timezone.utc),
        ))

    exceptions = list(intern.availability_exceptions.filter(
        start_at__lt=week_end_utc,
        end_at__gt=week_start_utc,
    ))
    unavailable = sorted(
        (item for item in exceptions if item.exception_type == AvailabilityException.ExceptionType.UNAVAILABLE),
        key=lambda item: item.start_at,
    )
    windows = [piece for window in windows for piece in _subtract(window, unavailable)]

    for exception in exceptions:
        if exception.exception_type != AvailabilityException.ExceptionType.EXTRA:
            continue
        start_at = max(exception.start_at, week_start_utc)
        end_at = min(exception.end_at, week_end_utc)
        if start_at < end_at:
            windows.append(AvailabilityWindow(start_at, end_at))

    return _merge(windows)
