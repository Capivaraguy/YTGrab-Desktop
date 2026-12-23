// ==UserScript==
// @name         YTGrab Desktop button
// @namespace    local
// @version      1.1
// @match        https://www.youtube.com/*
// @match        https://music.youtube.com/*
// @grant        none
// ==/UserScript==

(() => {
  const button = document.createElement("button");
  button.textContent = "Send to YTGrab";
  button.style.cssText = "position:fixed;right:16px;bottom:90px;z-index:9999;padding:10px 14px;border:0;border-radius:18px;background:#bd93f9;color:#282a36;cursor:pointer";
  button.onclick = () => {
    const link = new URL(location.href);
    ["t", "start", "time_continue"].forEach((key) => link.searchParams.delete(key));
    link.hash = "";
    location.href = `ytgrabdesk://open?url=${encodeURIComponent(link.href)}`;
  };
  document.body.appendChild(button);
})();
