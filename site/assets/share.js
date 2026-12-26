document.getElementById("share")?.addEventListener("click", async () => {
  const payload = {
    title: "Handwriting",
    text: "Teach it a real hand, then write new text in that handwriting.",
    url: "https://smolkapps.com/handwriting-generator/",
  };
  const button = document.getElementById("share");
  if (navigator.share) {
    try { await navigator.share(payload); return; } catch { /* fall through to copy */ }
  }
  try {
    await navigator.clipboard.writeText(payload.url);
    const before = button.textContent;
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = before; }, 1500);
  } catch {
    button.textContent = payload.url;
  }
});
