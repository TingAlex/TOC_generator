import type {Geometry, Role, Rect, Block, MaskSpec, Guide, Selection, Point, Pointer, PatchHit, PageItem} from './types.ts'
// toFixed follows the actual binary value. Exact halfway values at 4 decimals
// are odd multiples of 1/32, for which Python chooses the even neighbour.
export function round4(x:number){
const t=x*32
return Number.isInteger(t)&&t%2!==0 ? (Math.trunc(x*10000) + (Math.abs(t)%4===3?Math.sign(x):0))/10000 : Number(x.toFixed(4))
}
export const letter=(n:number)=>String.fromCharCode(65+n)
export const clamp=(x:number,a:number,b:number)=>Math.max(a,Math.min(b,x))
export const cloneData=<T>(x:T):T=>JSON.parse(JSON.stringify(x))
export const patchLabel = (role:Role) => role === "common" ? "公共" : role === "none" ? "全盖" : `仅 ${letter(role)}`;

export function blocks(g:Geometry, p={landscape:false}):Block[]{
  const gap = p.landscape ? 0.004 : 0.002,
    edges = [g.frame_x[0], ...g.vlines, g.frame_x[1]],
    out:Block[] = [];
  g.cols.forEach((col, c) => {
    const ys = [
      col.top,
      ...g.hcuts
        .filter((h) => h.col === c)
        .map((h) => h.y)
        .sort((a, b) => a - b),
      col.bottom,
    ];
    for (let i = 0; i < ys.length - 1; i++)
      out.push({
        c,
        x0: round4(edges[c] + (c ? gap : 0)),
        x1: round4(edges[c + 1] - (c < g.cols.length - 1 ? gap : 0)),
        y0: ys[i],
        y1: ys[i + 1],
        owner: g.owners[out.length],
        i: out.length,
      });
  });
  return out;
}

function normalize(geo:Geometry):Geometry {
  return {...geo,
    frame_x: geo.frame_x.map(round4), vlines: geo.vlines.map(round4),
    cols: geo.cols.map(c => ({top:round4(c.top),bottom:round4(c.bottom)})),
    hcuts: geo.hcuts.map(c => ({col:c.col,y:round4(c.y)})).sort((a,b) => a.col-b.col || a.y-b.y),
    patches: (geo.patches || []).map(p => ({rect:p.rect.map(round4) as Rect,role:p.role})),
  };

}
type Cell={rect:Rect;role:Role}
function cellsFor(bs:Block[],patches:Geometry['patches']){
  const xs = [...new Set([...bs.flatMap(b => [b.x0, b.x1]),
    ...patches.flatMap(p => [p.rect[0], p.rect[2]])])].sort((a,b) => a-b),
    ys = [...new Set([...bs.flatMap(b => [b.y0, b.y1]),
    ...patches.flatMap(p => [p.rect[1], p.rect[3]])])].sort((a,b) => a-b),
    strips:Cell[][] = [];
  const inside = (r:Rect,x:number,y:number) => r[0] <= x && x <= r[2] && r[1] <= y && y <= r[3];
  for (let x = 0; x < xs.length-1; x++) {
    const x0 = xs[x], x1 = xs[x+1], cells:Cell[] = [];
    if (round4(x1-x0) < .0001) continue;
    for (let y = 0; y < ys.length-1; y++) {
      const y0 = ys[y], y1 = ys[y+1];
      if (round4(y1-y0) < .0001) continue;
      const mx = (x0+x1)/2, my = (y0+y1)/2;
      let role:Role|null = null, found = false;
      for (let i = patches.length-1; i >= 0; i--)
        if (inside(patches[i].rect,mx,my)) {role=patches[i].role;found=true;break;}
      if (!found) {
        const b = bs.find(b => inside([b.x0,b.y0,b.x1,b.y1],mx,my));
        if (b) role = b.owner;
      }
      if(role!==null) cells.push({rect:[x0,y0,x1,y1],role});
    }
    strips.push(cells);
  }

return strips
}
export function compilePage(geo:Geometry,boundaryCount:number,landscape=false):MaskSpec[]{
geo=normalize(geo)
  const bs = blocks(geo, {landscape}), patches = geo.patches || [];
  // Preserve the legacy column-only merge and ordering without patches.
  if (!patches.length) {
    const rectangles = (j:number, last:boolean) => {
      const out:Rect[] = []; let previousCol = null;
      for (const b of bs) {
        if ((b.owner > j) !== last) continue;
        const r:Rect = [b.x0, b.y0, b.x1, b.y1];
        if (out.length && previousCol === b.c && out.at(-1)![3] === r[1])
          out.at(-1)![3] = r[3];
        else out.push(r);
        previousCol = b.c;
      }
      return out;
    };
    return Array.from({length: boundaryCount}, (_, j) => ({
      pdf1_last: rectangles(j, true), pdf2_first: rectangles(j, false),
    }));
  }

const strips=cellsFor(bs,patches)
  const merge = (masked:(role:Role)=>boolean) => {
    const out:Rect[] = []; let active = new Map<string,number>();
    for (const cells of strips) {
      const runs:Rect[] = [], next = new Map<string,number>();
      for (const {rect:r,role} of cells) {
        if (!masked(role)) continue;
        if (runs.length && runs.at(-1)![3] === r[1]) runs.at(-1)![3] = r[3];
        else runs.push([...r]);
      }
      for (const r of runs) {
        const key = `${r[1]},${r[3]}`; let i = active.get(key);
        if (i !== undefined && Math.abs(out[i][2]-r[0]) < .0001) out[i][2] = r[2];
        else {i=out.length;out.push(r);}
        next.set(key,i);
      }
      active = next;
    }
    return out;
  };
  return Array.from({length:boundaryCount}, (_,j) => ({
    pdf1_last:merge(r => r === "none" || (typeof r==="number" && r > j)),
    pdf2_first:merge(r => r === "none" || (typeof r==="number" && r <= j)),
  }));
}

function roles(g:Geometry,landscape:boolean){
 if(!g.patches?.length)return new Set<Role>(g.owners)
 const geo=normalize(g)
 return new Set(cellsFor(blocks(geo,{landscape}),geo.patches).flatMap(c=>c.map(x=>x.role)))
}
export function isAllPrev(g:Geometry,count=1,landscape=false){
const r=roles(g,landscape)
return count===1 && r.size===1 && r.has(0)
}
export function isRemovedPrev(p:PageItem){return !p.boundaries[0]?.same_page&&!roles(p.geometry,p.landscape).has(0)}
export function nonmonotone(g:Geometry){return g.owners.some((o,i,a)=>i>0&&o<a[i-1])}
export function enforceMonotone(g:Geometry){for(let i=1;i<g.owners.length;i++)g.owners[i]=Math.max(g.owners[i],g.owners[i-1])}
export function guides(g:Geometry, frame=false,landscape=false){
  const bs = blocks(g,{landscape}),
    ls:Guide[] = g.hcuts.map((h, i) => ({
      kind: "h",
      i,
      col: h.col,
      v: h.y,
      a: bs.find((b) => b.c === h.col)!.x0,
      b: bs.find((b) => b.c === h.col)!.x1,
    }));
  g.vlines.forEach((v, i) =>
    ls.push({
      kind: "v",
      i,
      v,
      a: Math.min(...g.cols.map((c) => c.top)),
      b: Math.max(...g.cols.map((c) => c.bottom)),
    }),
  );
  if (frame) {
    g.frame_x.forEach((v, i) => ls.push({ kind: "x", i, v, a: 0, b: 1 }));
    g.cols.forEach((c, i) => {
      for (const side of ["top", "bottom"] as const) {
        const b = bs.find((b) => b.c === i)!;
        ls.push({ kind: side, i, v: c[side], a: b.x0, b: b.x1 });
      }
    });
  }
  return ls;
}

export function sameGuide(a?:Selection|null,b?:Selection|null){return a&&b&&a.kind===b.kind&&a.i===b.i}
export function isVerticalGuide(l:Selection){return l.kind==="v"||l.kind==="x"}
export function hitGuide(p:Pointer,lines:Guide[]){
  return lines
    .map((l) => ({
      l,
      d:
        Math.abs(l.v - (isVerticalGuide(l) ? p.x : p.y)) *
        (isVerticalGuide(l) ? p.w : p.h),
      within:
        (isVerticalGuide(l) ? p.y : p.x) >= l.a - 0.015 &&
        (isVerticalGuide(l) ? p.y : p.x) <= l.b + 0.015,
    }))
    .filter((v) => v.within && v.d < 9)
    .sort((a, b) => a.d - b.d)[0]?.l;
}

export function hitPatch(g:Geometry,p:Pointer,interiors=true):PatchHit|null{
  const patches = g.patches || [];
  for (let i=patches.length-1;i>=0;i--) {
    const [a,b,c,d]=patches[i].rect,
      west=Math.abs(p.x-a)*p.w<=10,east=Math.abs(p.x-c)*p.w<=10,
      north=Math.abs(p.y-b)*p.h<=10,south=Math.abs(p.y-d)*p.h<=10;
    if (p.x<a-10/p.w || p.x>c+10/p.w || p.y<b-10/p.h || p.y>d+10/p.h) continue;
    const handle=(north?"n":south?"s":"")+(west?"w":east?"e":"");
    if (handle || (interiors && a<=p.x && p.x<=c && b<=p.y && p.y<=d))
      return {kind:"p",i,handle};
  }
  return null;
}

export function movePatchInGeometry(g:Geometry,p:Point,d:{original:Rect;patch:PatchHit;start:Point}){
  const r=d.original, q=g.patches[d.patch.i];
  let out=[...r];
  if (!d.patch.handle) {
    const dx=clamp(p.x-d.start.x,-r[0],1-r[2]),dy=clamp(p.y-d.start.y,-r[1],1-r[3]);
    out=[r[0]+dx,r[1]+dy,r[2]+dx,r[3]+dy];
  } else {
    const h=d.patch.handle;
    if(h.includes("w"))out[0]=clamp(p.x,0,r[2]-.008);
    if(h.includes("e"))out[2]=clamp(p.x,r[0]+.008,1);
    if(h.includes("n"))out[1]=clamp(p.y,0,r[3]-.008);
    if(h.includes("s"))out[3]=clamp(p.y,r[1]+.008,1);
  }
  q.rect=out.map(round4) as Rect;
}

export function colAt(g:Geometry,x:number){
  if (x < g.frame_x[0] || x > g.frame_x[1]) return -1;
  return g.vlines.filter((v) => v < x).length;
}
export function validY(g:Geometry, c:number, y:number, ignore = -1) {
  return (
    y > g.cols[c].top + 0.003 &&
    y < g.cols[c].bottom - 0.003 &&
    g.hcuts.every(
      (h, i) => i === ignore || h.col !== c || Math.abs(h.y - y) >= 0.006,
    )
  );
}

export function addCutToGeometry(g:Geometry,p:Point,verticalAxis:boolean,sectionCount:number,snap=(value:number,_vertical:boolean,_col:number)=>value):Selection|undefined{
const c=colAt(g,p.x)
  if (c < 0 || p.y < g.cols[c].top || p.y > g.cols[c].bottom) return;
  const v = round4(snap(verticalAxis ? p.x : p.y, verticalAxis, c));
  if (verticalAxis) {
    const left = c ? g.vlines[c - 1] : g.frame_x[0],
      right = c < g.vlines.length ? g.vlines[c] : g.frame_x[1];
    if (
      v <= g.frame_x[0] + 0.03 ||
      v >= g.frame_x[1] - 0.03 ||
      v - left < 0.05 ||
      right - v < 0.05
    )
      return;

      const old = blocks(g),
        oldOwners = old.filter((b) => b.c === c).map((b) => b.owner),
        last = oldOwners.at(-1)!,
        ys = g.hcuts.filter((h) => h.col === c).map((h) => h.y);
      g.vlines.splice(c, 0, v);
      g.cols.splice(c + 1, 0, cloneData(g.cols[c]));
      g.hcuts = g.hcuts.map((h) => ({
        col: h.col > c ? h.col + 1 : h.col,
        y: h.y,
      }));
      g.hcuts.push(...ys.map((y) => ({ col: c + 1, y })));
      g.hcuts.sort((a, b) => a.col - b.col || a.y - b.y);
      g.owners = old.flatMap((b, i) =>
        b.c === c && (!old[i + 1] || old[i + 1].c !== c)
          ? [b.owner, ...oldOwners.map(() => last)]
          : [b.owner],
      );

enforceMonotone(g)
return {kind:'v',i:c}
  } else {
    if (!validY(g, c, v)) return;
    const b = blocks(g).find((b) => b.c === c && b.y0 < v && v < b.y1);
    if (!b) return;
    const allLast = sectionCount > 1 && g.owners.every((o) => o === sectionCount - 1);

      g.hcuts.push({ col: c, y: v });
      g.hcuts.sort((a, b) => a.col - b.col || a.y - b.y);
      if (allLast) {
        for (let k = 0; k <= b.i; k++) g.owners[k] = 0;
        g.owners.splice(b.i + 1, 0, sectionCount - 1);
      } else {
        g.owners.splice(
          b.i + 1,
          0,
          Math.min(b.owner + 1, sectionCount - 1),
        );
      }

enforceMonotone(g)
    return {
      kind: "h",
      i: g.hcuts.findIndex((h) => h.col === c && h.y === v),
    };
  }

}
export function deleteSelectedFromGeometry(g:Geometry,line?:Selection|null){
if(line?.kind==='p'){g.patches.splice(line.i,1);return}
  if (!line || !["h", "v"].includes(line.kind)) return;

    const bs = blocks(g);
    if (line.kind === "h") {
      const cut = g.hcuts[line.i],
        lower = bs.find((b) => b.c === cut.col && b.y0 === cut.y);
      if (!lower) return;
      g.hcuts.splice(line.i, 1);
      g.owners.splice(lower.i, 1);
    } else {
      const c = line.i;
      g.owners = bs.filter((b) => b.c !== c + 1).map((b) => b.owner);
      g.vlines.splice(c, 1);
      g.cols.splice(c + 1, 1);
      g.hcuts = g.hcuts
        .filter((h) => h.col !== c + 1)
        .map((h) => ({ col: h.col > c + 1 ? h.col - 1 : h.col, y: h.y }));
    }

enforceMonotone(g)
}
export function moveGuideInGeometry(g:Geometry,l:Guide,p:Point){
  let v = round4(isVerticalGuide(l) ? p.x : p.y);
  if (l.kind === "h") {
    const h = g.hcuts[l.i],
      ys = g.hcuts
        .filter((other, i) => other.col === h.col && i !== l.i)
        .map((h) => h.y);
    let lo = g.cols[h.col].top + 0.0031,
      hi = g.cols[h.col].bottom - 0.0031;
    for (const y of ys)
      if (y < h.y) lo = Math.max(lo, y + 0.006);
      else hi = Math.min(hi, y - 0.006);
    h.y = round4(clamp(v, lo, hi));
  } else if (l.kind === "v") {
    const lo = Math.max(
        g.frame_x[0] + 0.0301,
        l.i ? g.vlines[l.i - 1] + 0.05 : 0,
      ),
      hi = Math.min(
        g.frame_x[1] - 0.0301,
        l.i < g.vlines.length - 1 ? g.vlines[l.i + 1] - 0.05 : 1,
      );
    g.vlines[l.i] = round4(clamp(v, lo, hi));
  } else if (l.kind === "x") {
    const lo = l.i
        ? Math.max(
            g.frame_x[0] + 0.0001,
            (g.vlines.at(-1) ?? -0.031) + 0.0301,
          )
        : 0,
      hi = l.i
        ? 1
        : Math.min(
            g.frame_x[1] - 0.0001,
            (g.vlines[0] ?? 1.031) - 0.0301,
          );
    g.frame_x[l.i] = round4(clamp(v, lo, hi));
  } else {
    const ys = g.hcuts.filter((h) => h.col === l.i).map((h) => h.y);
    const lo =
        l.kind === "top"
          ? 0
          : Math.max(
              g.cols[l.i].top + 0.0001,
              ...ys.map((y) => y + 0.0031),
            ),
      hi =
        l.kind === "bottom"
          ? 1
          : Math.min(
              g.cols[l.i].bottom - 0.0001,
              ...ys.map((y) => y - 0.0031),
            );
    g.cols[l.i][l.kind] = round4(clamp(v, lo, hi));
  }

enforceMonotone(g)
}
export function applyAllPrev(g:Geometry){
    g.vlines = [];
    g.cols = [{ top: Math.min(...g.cols.map((c) => c.top)), bottom: Math.max(...g.cols.map((c) => c.bottom)) }];
    g.hcuts = [];
    g.owners = [0];
    g.patches = [];

}
export function applyAllNext(g:Geometry,sectionCount=2){
if(sectionCount===2){applyAllPrev(g);g.owners=[1]}else{
      g.owners = g.owners.map((o) => (o === 0 ? 1 : o));
      g.patches = (g.patches || []).filter((p) => p.role !== 0);

}}
