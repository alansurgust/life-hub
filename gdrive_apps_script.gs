// Google Apps Script Web App for Life Hub OS (Google Drive Backup & Audio Upload)
// Configure Script Property `API_SECRET` in Project Settings -> Script Properties
// (must match GDRIVE_UPLOAD_SECRET / GDRIVE_BACKUP_SECRET on the server).

function _jsonOut(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function _isAuthorized(providedSecret) {
  var expected = PropertiesService.getScriptProperties().getProperty("API_SECRET");
  if (!expected || !String(expected).trim()) {
    return false; // Fail-closed when API_SECRET is not configured
  }
  return String(providedSecret || "") === String(expected).trim();
}

function doPost(e) {
  try {
    var payload = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (!_isAuthorized(payload.secret)) {
      return _jsonOut({ ok: false, error: "Unauthorized" });
    }
    if (!payload.data) {
      return _jsonOut({ ok: false, error: "Missing base64 data payload" });
    }

    var folderName = payload.folder || "SpeakUp Recordings";
    var folders = DriveApp.getFoldersByName(folderName);
    var folder = folders.hasNext() ? folders.next() : DriveApp.createFolder(folderName);

    var bytes = Utilities.base64Decode(payload.data);
    var blob = Utilities.newBlob(
      bytes,
      payload.mimeType || "audio/webm",
      payload.filename || ("SpeakUp_" + new Date().toISOString().slice(0, 19).replace(/:/g, "-") + ".webm")
    );
    var file = folder.createFile(blob);

    // Optional retention cleanup for old backups (minimum 1 day to prevent accidental wipe)
    var retentionDays = Number(payload.retentionDays || 0);
    if (retentionDays >= 1) {
      var cutoffMs = Date.now() - retentionDays * 86400000;
      var files = folder.getFiles();
      while (files.hasNext()) {
        var f = files.next();
        if (f.getId() !== file.getId() && f.getDateCreated().getTime() < cutoffMs) {
          f.setTrashed(true);
        }
      }
    }

    return _jsonOut({ ok: true, id: file.getId(), name: file.getName(), url: file.getUrl() });
  } catch (err) {
    return _jsonOut({ ok: false, error: String(err) });
  }
}
