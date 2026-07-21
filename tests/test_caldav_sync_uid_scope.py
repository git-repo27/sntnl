"""CalDAV events and tombstones are identified by ``(calendar_id, uid)``."""
import tempfile
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import core.database as cdb
from core.database import CalendarDeletedEvent, CalendarEvent, CalendarCal
from routes.calendar_routes import _record_caldav_delete_tombstone
from src import caldav_sync
from src.caldav_sync import _find_existing_event, _load_event_for_writeback

_TMPDB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_ENGINE = create_engine(f"sqlite:///{_TMPDB.name}", connect_args={"check_same_thread": False}, poolclass=NullPool)
cdb.Base.metadata.create_all(_ENGINE)
_TS = sessionmaker(bind=_ENGINE, autoflush=False, autocommit=False)


def _setup():
    db = _TS()
    try:
        db.query(CalendarDeletedEvent).delete()
        db.query(CalendarEvent).delete(); db.query(CalendarCal).delete()
        db.add(CalendarCal(id="calA", owner="alice", name="A"))
        db.add(CalendarCal(id="calB", owner="alice", name="B"))
        # dtstart/dtend are NOT NULL in the schema, so seed valid values.
        db.add(CalendarEvent(
            uid="shared@svc", calendar_id="calA", summary="Alice event",
            dtstart=datetime(2026, 6, 4, 9, 0), dtend=datetime(2026, 6, 4, 10, 0),
        ))
        db.commit()
    finally:
        db.close()


def test_lookup_for_other_calendar_does_not_find_same_owner_event():
    _setup()
    db = _TS()
    try:
        # A second calendar for Alice syncing the same uid must not resolve A.
        assert _find_existing_event(db, {}, "shared@svc", "calB") is None
        # Same calendar still resolves its own event (normal update path).
        own = _find_existing_event(db, {}, "shared@svc", "calA")
        assert own is not None and own.calendar_id == "calA"
    finally:
        db.close()


def test_existing_event_is_not_moved_between_same_owner_calendars():
    _setup()
    db = _TS()
    try:
        # Simulate the (fixed) sync deciding there is no existing row for calB.
        assert _find_existing_event(db, {}, "shared@svc", "calB") is None
        ev = db.query(CalendarEvent).filter(CalendarEvent.uid == "shared@svc").first()
        assert ev.calendar_id == "calA"  # unchanged — not hijacked
    finally:
        db.close()


def test_same_uid_in_two_calendars_inserts_and_one_calendar_delete_is_scoped():
    _setup()
    db = _TS()
    try:
        db.add(CalendarEvent(
            uid="shared@svc", calendar_id="calB", summary="Calendar B event",
            dtstart=datetime(2026, 6, 4, 11, 0),
            dtend=datetime(2026, 6, 4, 12, 0),
            remote_href="https://dav.example/alice/shared.ics",
        ))
        db.commit()

        matches = db.query(CalendarEvent).filter(
            CalendarEvent.uid == "shared@svc"
        ).all()
        assert {event.calendar_id for event in matches} == {"calA", "calB"}

        alice_event = db.query(CalendarEvent).filter_by(
            calendar_id="calA", uid="shared@svc"
        ).one()
        alice_event.calendar.source = "caldav"
        _record_caldav_delete_tombstone(db, alice_event, "alice")
        db.delete(alice_event)
        db.commit()

        assert db.query(CalendarEvent).filter_by(
            calendar_id="calA", uid="shared@svc"
        ).first() is None
        assert db.query(CalendarEvent).filter_by(
            calendar_id="calB", uid="shared@svc"
        ).one().summary == "Calendar B event"
        tombstone = db.query(CalendarDeletedEvent).filter_by(
            calendar_id="calA", uid="shared@svc"
        ).one()
        assert tombstone.owner == "alice"
    finally:
        db.close()


def test_pending_takes_precedence():
    _setup()
    db = _TS()
    try:
        sentinel = object()
        assert _find_existing_event(db, {"shared@svc": sentinel}, "shared@svc", "calB") is sentinel
    finally:
        db.close()


def test_writeback_rejects_unscoped_ambiguous_uid(monkeypatch):
    _setup()
    db = _TS()
    try:
        db.add(CalendarEvent(
            uid="shared@svc", calendar_id="calB", summary="Calendar B event",
            dtstart=datetime(2026, 6, 4, 11, 0),
            dtend=datetime(2026, 6, 4, 12, 0),
        ))
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr(cdb, "SessionLocal", _TS)

    with pytest.raises(ValueError, match="calendar_id is required"):
        _load_event_for_writeback("alice", "shared@svc")


class _FakeObject:
    def __init__(self, data, url):
        self.data = data
        self.url = url
        self.etag = '"etag"'


class _FakeRemoteCalendar:
    def __init__(self, url, name, hour):
        self.url = url
        self.name = name
        self._hour = hour

    def date_search(self, start, end, expand=False):
        day = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2)
        begins = day.replace(hour=self._hour, minute=0, second=0, microsecond=0)
        finishes = begins + timedelta(hours=1)
        data = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:duplicate@remote\r\n"
            f"DTSTART:{begins:%Y%m%dT%H%M%SZ}\r\n"
            f"DTEND:{finishes:%Y%m%dT%H%M%SZ}\r\n"
            f"SUMMARY:{self.name} event\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        return [_FakeObject(data, f"{self.url}/duplicate.ics")]


class _FakePrincipal:
    def calendars(self):
        return [
            _FakeRemoteCalendar("https://dav.example/cal-a", "A", 9),
            _FakeRemoteCalendar("https://dav.example/cal-b", "B", 11),
        ]


class _FakeClient:
    def __init__(self, **kwargs):
        self.session = types.SimpleNamespace(max_redirects=30)

    def principal(self):
        return _FakePrincipal()


def _install_fake_caldav(monkeypatch):
    fake = types.ModuleType("caldav")
    fake.DAVClient = _FakeClient
    errors = types.ModuleType("caldav.lib.error")
    errors.AuthorizationError = type("AuthorizationError", (Exception,), {})
    errors.NotFoundError = type("NotFoundError", (Exception,), {})
    lib = types.ModuleType("caldav.lib")
    lib.error = errors
    fake.lib = lib
    monkeypatch.setitem(sys.modules, "caldav", fake)
    monkeypatch.setitem(sys.modules, "caldav.lib", lib)
    monkeypatch.setitem(sys.modules, "caldav.lib.error", errors)
    monkeypatch.setattr(cdb, "SessionLocal", _TS)


def test_sync_same_uid_into_two_calendars_then_delete_one_is_scoped(monkeypatch):
    _install_fake_caldav(monkeypatch)
    db = _TS()
    try:
        db.query(CalendarDeletedEvent).delete()
        db.query(CalendarEvent).delete()
        db.query(CalendarCal).delete()
        db.commit()
    finally:
        db.close()

    result = caldav_sync._sync_blocking(
        "alice", "https://dav.example/principal", "alice", "secret", "account-1"
    )
    assert result["errors"] == []
    assert result["calendars"] == 2
    assert result["events"] == 2

    db = _TS()
    try:
        matches = db.query(CalendarEvent).filter_by(uid="duplicate@remote").all()
        assert len(matches) == 2
        assert len({event.calendar_id for event in matches}) == 2
        assert {event.summary for event in matches} == {"A event", "B event"}

        deleted = next(event for event in matches if event.summary == "A event")
        surviving_calendar_id = next(
            event.calendar_id for event in matches if event.summary == "B event"
        )
        deleted_calendar_id = deleted.calendar_id
        _record_caldav_delete_tombstone(db, deleted, "alice")
        db.delete(deleted)
        db.commit()

        assert db.query(CalendarEvent).filter_by(
            calendar_id=deleted_calendar_id, uid="duplicate@remote"
        ).first() is None
        assert db.query(CalendarEvent).filter_by(
            calendar_id=surviving_calendar_id, uid="duplicate@remote"
        ).one().summary == "B event"
        assert db.query(CalendarDeletedEvent).filter_by(
            calendar_id=deleted_calendar_id, uid="duplicate@remote"
        ).one().owner == "alice"
    finally:
        db.close()
