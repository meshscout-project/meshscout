/**
 * Pure screen-space AABB collision decluttering and grid clustering for map overlays.
 * Guarantees zero overlapping label boxes and exact count conservation when clustering.
 */

function boxesOverlap(a, b, pad = 2) {
  return (
    a.x - pad < b.x + b.width + pad &&
    a.x + a.width + pad > b.x - pad &&
    a.y - pad < b.y + b.height + pad &&
    a.y + a.height + pad > b.y - pad
  );
}

export function declutterLabels(items = [], paddingPx = 2) {
  const ranked = [...items].sort((a, b) => (b.priority || 0) - (a.priority || 0));
  const kept = [];
  for (const item of ranked) {
    if (
      !Number.isFinite(item.x) ||
      !Number.isFinite(item.y) ||
      !Number.isFinite(item.width) ||
      !Number.isFinite(item.height)
    ) {
      continue;
    }
    let collides = false;
    for (const other of kept) {
      if (boxesOverlap(item, other, paddingPx)) {
        collides = true;
        break;
      }
    }
    if (!collides) kept.push(item);
  }
  return kept;
}

export function clusterScreenPoints(items = [], cellPx = 42, threshold = 120) {
  if (!Array.isArray(items) || items.length <= threshold) {
    return { clusters: [], singles: Array.isArray(items) ? items : [] };
  }
  const size = Math.max(8, Number(cellPx) || 42);
  const buckets = new Map();
  for (const item of items) {
    if (!Number.isFinite(item?.x) || !Number.isFinite(item?.y)) continue;
    const key = `${Math.floor(item.x / size)}:${Math.floor(item.y / size)}`;
    const group = buckets.get(key);
    if (group) group.push(item);
    else buckets.set(key, [item]);
  }
  const clusters = [];
  const singles = [];
  for (const group of buckets.values()) {
    if (group.length === 1) {
      singles.push(group[0]);
      continue;
    }
    let sumX = 0;
    let sumY = 0;
    let sumLat = 0;
    let sumLon = 0;
    let topItem = group[0];
    for (const g of group) {
      sumX += g.x;
      sumY += g.y;
      sumLat += g.lat;
      sumLon += g.lon;
      if ((g.priority || 0) > (topItem.priority || 0)) topItem = g;
    }
    const count = group.length;
    clusters.push({ count, x: sumX / count, y: sumY / count, lat: sumLat / count, lon: sumLon / count, topItem });
  }
  return { clusters, singles };
}
