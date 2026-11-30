function snapshot() {
  if (!['chatgpt.com', 'gemini.google.com', '127.0.0.1'].includes(location.hostname)) {
    return { error: 'Open a supported synthetic study tab first.' };
  }
  const counts = new Map();
  for (const entry of performance.getEntriesByType('resource')) {
    const url = new URL(entry.name);
    if (!['https:', 'http:'].includes(url.protocol)) continue;
    counts.set(url.hostname, (counts.get(url.hostname) || 0) + 1);
  }
  return {
    observed_utc: new Date().toISOString(),
    source: 'document resource timing',
    page_hostname: location.hostname,
    document_time_origin_ms: performance.timeOrigin,
    domains: Object.fromEntries([...counts].sort(([a], [b]) => a.localeCompare(b)))
  };
}

document.getElementById('save').onclick = async () => {
  const status = document.getElementById('status');
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    const [{result}] = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: snapshot});
    if (result.error) throw new Error(result.error);
    const data = new Blob([JSON.stringify(result, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(data);
    const link = document.createElement('a');
    link.href = url;
    link.download = `domains-${result.page_hostname}-${Date.now()}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    status.textContent = 'Snapshot downloaded.';
  } catch (error) {
    status.textContent = error.message;
  }
};
