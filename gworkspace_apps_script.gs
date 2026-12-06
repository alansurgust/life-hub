// Google Apps Script Web App for Life Hub OS (Calendar + Gmail Bridge)
// Deploy as Web App: Execute as "Me", Who has access: "Anyone"
// Set API_SECRET below to match GWORKSPACE_SECRET in Render Environment (optional but recommended).

const API_SECRET = ""; // e.g. "my-super-secret-key"

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (API_SECRET && body.secret !== API_SECRET) {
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
