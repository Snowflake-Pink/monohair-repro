import { curveLengths, pointAtLength, selectedSamples } from './diy-inspect.mjs';

const dot = (a, b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
const unit = value => {
  const length = Math.hypot(...value);
  return length > 1e-10 ? value.map(v => v/length) : [0, 0, 1];
};
const percentile = (sorted, fraction) => sorted[Math.round((sorted.length - 1)*fraction)];

// Every interval represents a strand that can reach the guide while leaving protected length.
// Prefer an outer position with meaningful coverage so the suggestion starts as a trim.
function guidePosition(intervals, bounds, preferHigher = true) {
  if (!intervals.length) return null;
  const low = Math.max(bounds[0], Math.floor(intervals.reduce((min, [a]) => Math.min(min, a), Infinity)));
  const high = Math.min(bounds[1], Math.ceil(intervals.reduce((max, [, b]) => Math.max(max, b), -Infinity)));
  if (low > high) return null;
  const counts = new Int32Array(high - low + 2);
  for (const [a, b] of intervals) {
    const first = Math.max(low, Math.ceil(a));
    const last = Math.min(high, Math.floor(b));
    if (first > last) continue;
    counts[first-low]++;
    counts[last-low+1]--;
  }
  let peak = 0;
  for (let i=0; i<=high-low; i++) {
    if (i) counts[i] += counts[i-1];
    peak = Math.max(peak, counts[i]);
  }
  if (!peak) return null;
  const threshold = Math.ceil(peak*.60);
  const index = preferHigher ? counts.findLastIndex(n => n >= threshold) : counts.findIndex(n => n >= threshold);
  return low + index;
}

function liftedDirection(normal, elevation, offset) {
  const n = unit(normal);
  let tangent = [0, 0, -1].map((v, i) => v + n[2]*n[i]);
  if (Math.hypot(...tangent) < 1e-10) tangent = [1, 0, 0];
  const fall = unit(tangent);
  const across = [n[1]*fall[2]-n[2]*fall[1], n[2]*fall[0]-n[0]*fall[2], n[0]*fall[1]-n[1]*fall[0]];
  const radians = angle => angle*Math.PI/180;
  const e = radians(elevation), phi = radians(offset);
  return unit(n.map((v, i) => Math.sin(e)*v + Math.cos(e)*(Math.cos(phi)*fall[i] + Math.sin(phi)*across[i])));
}

/** Suggest ordinary, portable plan parameters from the original visible strands and active selection. */
export function fitOperationToSource(descriptor, arrays, operation) {
  if (operation.type === 'dye') return null;
  const stage = descriptor.stages[0], points = arrays[stage.current], offsets = arrays[stage.offsets];
  const selected = selectedSamples(descriptor, arrays, operation.selection);
  const size = Math.min(12000, selected.length);
  const sample = Array.from({length:size}, (_, i) => selected[Math.floor((i+.5)*selected.length/size)]);
  const strands = sample.map(index => {
    const start = offsets[index], end = offsets[index+1], arc = curveLengths(points,start,end);
    return { index, start, end, arc, length: arc.at(-1)*1000 };
  }).filter(strand => strand.length > 1);
  if (!strands.length) return null;

  const sizes = strands.map(strand => strand.length).sort((a,b) => a-b);
  const typical = percentile(sizes,.60);
  const protect = Math.min(operation.min_keep_length_mm ?? 20, Math.max(2, Math.round(percentile(sizes,.35)*.45)));
  const next = { ...operation, min_keep_length_mm: protect };

  if (next.type === 'cut_length') {
    next.length_mm = Math.min(2000, Math.max(protect, Math.round(typical*.85)));
  } else if (next.type === 'cut_plane') {
    const slope = next.slope ?? 0;
    const depth = p => (descriptor.nose_z_m - p[2] + slope*p[1])*1000;
    const intervals = [];
    for (const {start,end,arc,length} of strands) {
      if (length <= protect+1) continue;
      let near = depth(pointAtLength(points,start,arc,protect/1000));
      let far = near;
      for (let i=start; i<end; i++) {
        const d = depth(points.subarray(i*3,i*3+3));
        if (arc[i-start]*1000 <= protect) near = Math.max(near,d);
        else far = Math.max(far,d);
      }
      if (far > near+1) intervals.push([near,far-.5]);
    }
    const height = guidePosition(intervals,[-600,600]);
    if (height === null) return null;
    delete next.guide;
    next.height_below_nose_mm = height;
    next.slope = slope;
    next.jitter_mm = 0;
  } else if (next.type === 'cut_lifted') {
    if (!arrays.root_normals) return null;
    const elevation = next.elevation_deg ?? 90, offset = next.overdirection_deg ?? 0;
    const directions = [[1,0,0],[-1,0,0],[0,-1,0],[0,1,0],[0,0,1]];
    const normal = next.guide?.type === 'plane' ? unit(next.guide.normal) : directions[0];
    const rays = strands.filter(s => s.length > protect+2).map(({index,start,length}) => {
      const root = points.subarray(start*3,start*3+3);
      const direction = liftedDirection(arrays.root_normals.subarray(index*3,index*3+3),elevation,offset);
      return {root,direction,length};
    });
    // Try the user's orientation first, then the head's other side/top planes if no ray can reach it.
    for (const axis of [normal,...directions]) {
      const intervals = rays.flatMap(({root,direction,length}) => {
        const base = dot(root,axis)*1000, rate = dot(direction,axis);
        if (rate <= .10) return [];
        return [[base+rate*protect,base+rate*(length-2)]];
      });
      const distance = guidePosition(intervals,[-3000,3000]);
      if (distance === null) continue;
      return {...next,elevation_deg:elevation,overdirection_deg:offset,jitter_mm:0,
        guide:{type:'plane',normal:axis,point_mm:axis.map(v => v*distance)}};
    }
    return null;
  } else if (next.type === 'perm') {
    delete next.min_keep_length_mm;
    next.rod_diameter_mm = Math.min(24, Math.max(4, Math.round(typical*.32)));
    next.root_protect_mm = Math.min(30, Math.max(2, Math.round(typical*.15)));
    next.zone = { from_tip_mm: Math.min(70, Math.max(4, Math.round(typical*.75))) };
    next.transition_mm = Math.min(10, Math.max(1, Math.round(typical*.12)));
  }
  return next;
}
