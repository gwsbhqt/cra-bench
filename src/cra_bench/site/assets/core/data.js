const cache = new Map();

function loadJson(path) {
  if (!cache.has(path)) {
    const request = fetch(path).then(async response => {
      if (!response.ok) throw new Error(`Could not load ${path} (HTTP ${response.status}).`);
      try {
        return await response.json();
      } catch (error) {
        throw new Error(`Invalid JSON in ${path}.`, { cause: error });
      }
    }, error => {
      throw new Error(`Could not reach ${path}.`, { cause: error });
    }).catch(error => {
      if (cache.get(path) === request) cache.delete(path);
      throw error;
    });
    cache.set(path, request);
  }
  return cache.get(path);
}

function pathSegment(value) {
  if (typeof value !== "string" || !value || value === "." || value === ".." || /[\\/]/.test(value)) {
    throw new TypeError("Expected a non-empty data path segment.");
  }
  return encodeURIComponent(value);
}

export function loadManifest() {
  return loadJson("./data/manifest.json");
}

export function loadBundle(runSlug) {
  return loadJson(`./data/runs/${pathSegment(runSlug)}/bundle.json`);
}

export function loadTaskShard(runSlug, taskId) {
  return loadJson(`./data/runs/${pathSegment(runSlug)}/tasks/${pathSegment(taskId)}.json`);
}

export function clearCache() {
  cache.clear();
}
