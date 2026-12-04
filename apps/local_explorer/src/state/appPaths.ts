// Keep navigation and API calls within a reverse-proxy mount such as
// /interpretability/, including when users open a deep link directly.
export function applicationRoot(pathname = typeof window === "undefined" ? "/" : window.location.pathname) {
  const parts = pathname.replace(/\/+$/, "").split("/");
  const last = parts[parts.length - 1];
  if (["try", "explorer", "dataset-test", "index.html", "landing.html", "index"].includes(last)) parts.pop();
  return `${parts.join("/").replace(/\/+$/, "")}/`;
}

export function applicationPath(page: "try" | "explorer" | "dataset-test") {
  return applicationRoot() + page;
}
