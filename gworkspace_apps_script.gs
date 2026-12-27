// Google Apps Script Web App for Life Hub OS (Calendar + Gmail Bridge)
// Deploy as Web App: Execute as "Me", Who has access: "Anyone"
// REQUIRED: Set Script Property `API_SECRET` in Project Settings -> Script Properties
// to match GWORKSPACE_SECRET in Render Environment (fails closed if unset).

function _getExpectedSecret() {
  const prop = PropertiesService.getScriptProperties().getProperty("API_SECRET");
  return String(prop || "").trim();
}

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    const expectedSecret = _getExpectedSecret();
    if (!expectedSecret || String(body.secret || "") !== expectedSecret) {
      return _jsonOut({ ok: false, error: "Unauthorized" });
    }

    const action = String(body.action || "").trim();
    const tz = "Asia/Ho_Chi_Minh";

    if (action === "ping") {
      return _jsonOut({ ok: true, service: "Life Hub Google Workspace Bridge" });
    }

    if (action === "calendar_list") {
      const start = body.start ? new Date(body.start) : new Date();
      const end = body.end ? new Date(body.end) : new Date(start.getTime() + 7 * 86400000);
      const cal = CalendarApp.getDefaultCalendar();
      const events = cal.getEvents(start, end).slice(0, 25).map(ev => ({
        id: ev.getId(),
        title: ev.getTitle(),
        start: Utilities.formatDate(ev.getStartTime(), tz, "yyyy-MM-dd HH:mm"),
        end: Utilities.formatDate(ev.getEndTime(), tz, "yyyy-MM-dd HH:mm"),
        all_day: ev.isAllDayEvent(),
        location: ev.getLocation() || "",
        description: (ev.getDescription() || "").slice(0, 180)
      }));
      return _jsonOut({ ok: true, events: events });
    }

    if (action === "calendar_create") {
      const title = String(body.title || "").trim();
      const start = new Date(body.start);
      const end = body.end ? new Date(body.end) : new Date(start.getTime() + 3600000);
      if (!title || isNaN(start.getTime()) || isNaN(end.getTime())) {
        return _jsonOut({ ok: false, error: "Invalid title or start/end time" });
      }
      const cal = CalendarApp.getDefaultCalendar();
      const opts = {};
      if (body.description) opts.description = String(body.description);
      if (body.location) opts.location = String(body.location);
      const ev = cal.createEvent(title, start, end, opts);
      return _jsonOut({
        ok: true,
        event: {
          id: ev.getId(),
          title: ev.getTitle(),
          start: Utilities.formatDate(ev.getStartTime(), tz, "yyyy-MM-dd HH:mm"),
          end: Utilities.formatDate(ev.getEndTime(), tz, "yyyy-MM-dd HH:mm")
        }
      });
    }

    if (action === "calendar_delete") {
      const eventId = String(body.event_id || "").trim();
      if (!eventId) return _jsonOut({ ok: false, error: "event_id required" });
      const cal = CalendarApp.getDefaultCalendar();
      let deleted = 0;
      try {
        const ev = cal.getEventById(eventId);
        if (ev) {
          ev.deleteEvent();
          deleted = 1;
        }
      } catch (e1) {}
      return _jsonOut({ ok: true, deleted: deleted });
    }

    if (action === "calendar_update") {
      const eventId = String(body.event_id || "").trim();
      if (!eventId) return _jsonOut({ ok: false, error: "event_id required" });
      const cal = CalendarApp.getDefaultCalendar();
      const ev = cal.getEventById(eventId);
      if (!ev) return _jsonOut({ ok: false, error: "Event not found on Google Calendar" });
      if (body.title) ev.setTitle(String(body.title).trim());
      if (body.start && body.end) {
        const sDt = new Date(body.start);
        const eDt = new Date(body.end);
        if (!isNaN(sDt.getTime()) && !isNaN(eDt.getTime())) ev.setTime(sDt, eDt);
      }
      if (body.location !== undefined) ev.setLocation(String(body.location || ""));
      if (body.description !== undefined) ev.setDescription(String(body.description || ""));
      return _jsonOut({ ok: true, id: ev.getId() });
    }

    if (action === "gmail_recent") {
      const query = String(body.query || "in:inbox").trim();
      const limit = Math.min(Math.max(Number(body.limit || 8), 1), 15);
      const threads = GmailApp.search(query, 0, limit);
      const messages = threads.map(th => {
        const msgs = th.getMessages();
        const last = msgs[msgs.length - 1];
        return {
          subject: th.getFirstMessageSubject() || "(No subject)",
          from: last.getFrom(),
          date: Utilities.formatDate(last.getDate(), tz, "yyyy-MM-dd HH:mm"),
          unread: th.isUnread(),
          snippet: (last.getPlainBody() || "").replace(/\s+/g, " ").trim().slice(0, 180)
        };
      });
      return _jsonOut({ ok: true, messages: messages });
    }

    return _jsonOut({ ok: false, error: "Unknown action: " + action });
  } catch (err) {
    return _jsonOut({ ok: false, error: String(err) });
  }
}

function _jsonOut(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
