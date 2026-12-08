// Small upgrades over plain forms. Without this file every form still works by a normal post and redirect.
(function () {
  "use strict";

  // Answers: post in the background and swap in the new page, so the scroll position and focus stay calm.
  document.addEventListener("submit", async function (e) {
    var form = e.target;
    if (!form.matches("form[data-answer]") || !window.fetch || !window.DOMParser) return;
    e.preventDefault();
    var buttons = document.querySelectorAll("form[data-answer] button");
    buttons.forEach(function (b) { b.disabled = true; });
    form.querySelector("button").setAttribute("aria-busy", "true");
    var res;
    try {
      res = await fetch(form.action, { method: "POST", body: new FormData(form) });
    } catch (err) {
      form.submit(); // nothing reached the server: fall back to the plain post
      return;
    }
    var doc = new DOMParser().parseFromString(await res.text(), "text/html");
    var next = doc.getElementById("page");
    if (!next) { window.location.href = res.url; return; }
    document.getElementById("page").replaceWith(next);
    document.title = doc.title;
    var url = new URL(res.url);
    history.replaceState(null, "", url.pathname); // the note's one-time token is not kept in the address
    var note = document.querySelector(".flash");
    if (note) note.focus();
  });

  // Upload: drag and drop onto the box, show the chosen file, and say that the check is running.
  var drop = document.getElementById("drop");
  if (drop) {
    var input = drop.querySelector("input[type=file]");
    var chosen = document.getElementById("chosen");
    var show = function () { chosen.textContent = input.files.length ? input.files[0].name : ""; };
    input.addEventListener("change", show);
    ["dragenter", "dragover"].forEach(function (t) {
      drop.addEventListener(t, function (e) { e.preventDefault(); drop.classList.add("over"); });
    });
    ["dragleave", "drop"].forEach(function (t) {
      drop.addEventListener(t, function () { drop.classList.remove("over"); });
    });
    drop.addEventListener("drop", function (e) {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); }
    });
    document.getElementById("upload").addEventListener("submit", function () {
      var send = document.getElementById("send");
      send.setAttribute("aria-busy", "true");
      send.textContent = "Checking the bill…";
    });
  }
})();
