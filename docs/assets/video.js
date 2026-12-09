// Background videos. The HTML carries only a poster; this script attaches the sources.
// Reduced motion or a viewport under 760 px: nothing is fetched and the poster stays.
// Videos without data-eager load only when they scroll into view. Slot files: /assets/video/<slot>{.webm,-720.mp4,-1080.mp4}.
(function () {
  var BASE = "/assets/video/";
  var buttons = document.querySelectorAll("[data-pause]");
  var still = matchMedia("(prefers-reduced-motion: reduce)").matches || matchMedia("(max-width: 759px)").matches;
  if (still) {
    buttons.forEach(function (b) { b.hidden = true; });
    return;
  }
  var wide = matchMedia("(min-width: 1281px)").matches;

  function attach(video) {
    if (video.hasAttribute("data-loaded")) return;
    video.setAttribute("data-loaded", "");
    var slot = video.getAttribute("data-video");
    var files = wide
      ? [[slot + "-1080.mp4", "video/mp4"], [slot + ".webm", "video/webm"]]
      : [[slot + ".webm", "video/webm"], [slot + "-720.mp4", "video/mp4"]];
    files.forEach(function (f) {
      var source = document.createElement("source");
      source.src = BASE + f[0];
      source.type = f[1];
      video.appendChild(source);
    });
    video.load();
    var played = video.play();
    if (played && played.catch) played.catch(function () {}); // autoplay refused: the poster stays
  }

  var lazy = [];
  document.querySelectorAll("video[data-video]").forEach(function (video) {
    if (video.hasAttribute("data-eager")) attach(video);
    else lazy.push(video);
  });
  if (lazy.length && !("IntersectionObserver" in window)) lazy.forEach(attach);
  else if (lazy.length) {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        attach(entry.target);
        observer.unobserve(entry.target);
      });
    }, { rootMargin: "200px" });
    lazy.forEach(function (video) { observer.observe(video); });
  }

  buttons.forEach(function (button) {
    var video = document.querySelector(button.getAttribute("data-pause"));
    if (!video) return;
    button.addEventListener("click", function () {
      var paused = button.hasAttribute("data-paused");
      if (paused) { video.play(); button.removeAttribute("data-paused"); button.setAttribute("aria-label", "Pause video"); }
      else { video.pause(); button.setAttribute("data-paused", ""); button.setAttribute("aria-label", "Play video"); }
    });
  });
})();
