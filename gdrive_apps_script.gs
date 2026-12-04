function doPost(e) {
  try {
    var payload = JSON.parse(e.postData.contents);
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

    return ContentService.createTextOutput(
      JSON.stringify({ ok: true, id: file.getId(), name: file.getName(), url: file.getUrl() })
    ).setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(
      JSON.stringify({ ok: false, error: String(err) })
    ).setMimeType(ContentService.MimeType.JSON);
  }
}
