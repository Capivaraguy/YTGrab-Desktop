// ==UserScript==
// @name         YTGrab Desktop button
// @namespace    local
// @version      1.3
// @match        https://www.youtube.com/*
// @match        https://music.youtube.com/*
// @grant        none
// ==/UserScript==

// Adds a button that hands the page's link to the app through ytgrabdesk://.
// It makes no network requests of its own.

(() => {
  const music = location.hostname === "music.youtube.com";

  // Where the button goes on each kind of page. The first visible match wins.
  const SPOTS = {
    watch: ["ytd-watch-metadata #top-level-buttons-computed", "ytd-watch-metadata #actions-inner"],
    playlist: [
      "ytd-browse[page-subtype='playlist'] yt-flexible-actions-view-model",
      "ytd-browse[page-subtype='playlist'] ytd-playlist-header-renderer .metadata-action-bar",
    ],
    song: ["ytmusic-player-bar .middle-controls"],
    album: [
      "ytmusic-responsive-header-renderer #action-buttons",
      "ytmusic-responsive-header-renderer .buttons",
      "ytmusic-detail-header-renderer ytmusic-menu-renderer",
    ],
  };

  const pageKind = () => {
    if (location.pathname === "/watch") return music ? "song" : "watch";
    if (location.pathname === "/playlist") return music ? "album" : "playlist";
    return null;
  };

  const button = document.createElement("button");
  button.type = "button";
  button.title = "Send this link to YTGrab";
  const icon = document.createElement("span");
  icon.textContent = "\u2913";
  icon.style.cssText = "color:#bd93f9;font-size:18px;font-weight:bold;margin-right:6px";
  const label = document.createElement("span");
  button.append(icon, label);

  button.onclick = (event) => {
    event.stopPropagation(); // don't also trigger the player bar underneath
    const link = new URL(location.href);
    ["t", "start", "time_continue"].forEach((key) => link.searchParams.delete(key));
    link.hash = "";
    location.href = `ytgrabdesk://open?url=${encodeURIComponent(link.href)}`;
  };

  // Matches YouTube's own pill buttons; colours follow its light or dark theme.
  const PILL = "display:inline-flex;align-items:center;justify-content:center;flex:none;height:36px;" +
    "padding:0 16px;border:0;border-radius:18px;cursor:pointer;white-space:nowrap;" +
    "font:500 14px Roboto,Arial,sans-serif;";

  // YouTube marks its dark theme with a "dark" attribute on the page.
  const dark = () => document.documentElement.hasAttribute("dark");

  function style(kind, floating) {
    let look = "margin:0 8px 0 0;" + (dark()
      ? "background:rgba(255,255,255,.1);color:#f1f1f1;"
      : "background:rgba(0,0,0,.05);color:#0f0f0f;");
    if (music) look = "margin:0 8px;background:rgba(255,255,255,.1);color:#fff;";
    if (kind === "playlist") look = "margin:8px 8px 0 0;background:rgba(255,255,255,.15);color:#fff;";
    if (floating) look = "position:fixed;right:16px;bottom:90px;z-index:9999;background:#282a36;color:#f8f8f2;" +
      "box-shadow:0 2px 8px rgba(0,0,0,.4);";
    button.style.cssText = PILL + look;
    label.textContent = kind === "song" && !floating ? "YTGrab" : "Send to YTGrab";
  }

  const visible = (element) => element.getClientRects().length > 0;
  let missingSince = 0;
  let current = "";

  function place() {
    const kind = pageKind();
    const look = `${kind}-${dark()}`; // restyle when the page or theme changes
    if (!kind) {
      button.remove();
      missingSince = 0;
      return;
    }
    // YouTube keeps old pages hidden in the background, so only use a visible spot.
    const spot = SPOTS[kind].flatMap((s) => [...document.querySelectorAll(s)]).find(visible);
    if (spot) {
      missingSince = 0;
      if (button.parentElement !== spot || current !== look) {
        style(kind, false);
        spot.prepend(button);
        current = look;
      }
      return;
    }
    // If YouTube changes its layout, fall back to a corner button after a few seconds.
    missingSince = missingSince || Date.now();
    if (Date.now() - missingSince > 4000 && (button.parentElement !== document.body || current !== look)) {
      style(kind, true);
      document.body.appendChild(button);
      current = look;
    }
  }

  // Both sites change pages without reloading, so keep checking.
  setInterval(place, 700);
  place();
})();
