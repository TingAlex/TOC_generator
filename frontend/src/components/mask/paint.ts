import {blocks,letter,patchLabel} from '../../lib/geometry'
import type {PageItem,Selection} from '../../lib/types'
export function paintGuides(ctx:CanvasRenderingContext2D,p:PageItem,w:number,h:number,frame=false,labels=true,selected?:Selection|null) {
  const g = p.geometry,
    gap = p.landscape ? 0.004 : 0.002,
    edges = [g.frame_x[0], ...g.vlines, g.frame_x[1]];
  ctx.save();
  ctx.strokeStyle = "#ef404e";
  ctx.lineWidth = 2;
  const drawLine = (x0:number,y0:number,x1:number,y1:number) => {
    ctx.beginPath();
    ctx.moveTo(x0 * w, y0 * h);
    ctx.lineTo(x1 * w, y1 * h);
    ctx.stroke();
  };
  for (const v of g.vlines)
    drawLine(
      v,
      Math.min(...g.cols.map((c) => c.top)),
      v,
      Math.max(...g.cols.map((c) => c.bottom)),
    );
  for (const cut of g.hcuts) {
    const c = cut.col;
    drawLine(
      edges[c] + (c ? gap : 0),
      cut.y,
      edges[c + 1] - (c < g.cols.length - 1 ? gap : 0),
      cut.y,
    );
  }
  if (frame) {
    ctx.strokeStyle = "#526880";
    ctx.setLineDash([5, 4]);
    g.cols.forEach((c, i) => {
      ctx.strokeRect(
        (edges[i] + (i ? gap : 0)) * w,
        c.top * h,
        (edges[i + 1] -
          edges[i] -
          (i ? gap : 0) -
          (i < g.cols.length - 1 ? gap : 0)) *
          w,
        (c.bottom - c.top) * h,
      );
    });
    ctx.setLineDash([]);
    ctx.fillStyle = "#52688099";
    ctx.font = "11px system-ui";
    ctx.textAlign = "center";
    g.cols.forEach((c, i) => {
      const x = ((edges[i] + edges[i + 1]) / 2) * w;
      ctx.fillText(
        "保留（页眉/页脚/边栏）",
        x,
        Math.max(13, (c.top * h) / 2),
      );
      if (c.bottom < 0.98)
        ctx.fillText(
          "保留（页眉/页脚/边栏）",
          x,
          ((1 + c.bottom) / 2) * h,
        );
    });
    if (g.frame_x[0] > 0.04 || g.frame_x[1] < 0.96) {
      ctx.save();
      ctx.translate(
        (g.frame_x[0] > 0.04
          ? g.frame_x[0] / 2
          : (1 + g.frame_x[1]) / 2) * w,
        h / 2,
      );
      ctx.rotate(-Math.PI / 2);
      ctx.fillText("保留（页眉/页脚/边栏）", 0, 0);
      ctx.restore();
    }
  }
  if (labels) {
    for (const b of blocks(g, p)) {
      const text = letter(b.owner) + " " + p.sections[b.owner];
      ctx.font = "12px system-ui";
      const s = text.length > 19 ? text.slice(0, 18) + "…" : text,
        tw = Math.min(ctx.measureText(s).width + 14, w * 0.85),
        x = ((b.x0 + b.x1) * w) / 2,
        y = ((b.y0 + b.y1) * h) / 2;
      ctx.fillStyle = "#222936ee";
      ctx.fillRect(x - tw / 2, y - 11, tw, 22);
      ctx.fillStyle = "white";
      ctx.textAlign = "center";
      ctx.fillText(s, x, y + 4, tw - 6);
    }
  }
  paintPatches(ctx,p,w,h,labels,selected);
  ctx.restore();
}

function paintPatches(ctx:CanvasRenderingContext2D,p:PageItem,w:number,h:number,labels:boolean,selected?:Selection|null){
  for (const [i, patch] of (p.geometry.patches || []).entries()) {
    const [x0,y0,x1,y1] = patch.rect,
      color = patch.role === "common" ? "#34d399" : patch.role === "none" ? "#f87171" : "#60a5fa",
      active = selected?.kind === "p" && selected.i === i;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = patch.role === "common" ? "rgba(52, 211, 153, 0.10)" :
      patch.role === "none" ? "rgba(248, 113, 113, 0.12)" : "rgba(96, 165, 250, 0.10)";
    ctx.lineWidth = active ? 2.5 : 1.5;
    ctx.setLineDash(active ? [] : [6,4]);
    ctx.fillRect(x0*w,y0*h,(x1-x0)*w,(y1-y0)*h);
    ctx.strokeRect(x0*w,y0*h,(x1-x0)*w,(y1-y0)*h);
    if (active) {
      ctx.fillStyle = color;
      for (const x of [x0,x1]) for (const y of [y0,y1]) ctx.fillRect(x*w-3,y*h-3,6,6);
    }
    if (labels) {
      ctx.setLineDash([]); ctx.font = "11px system-ui";ctx.textAlign="left";
      ctx.fillStyle = color;ctx.fillText(patchLabel(patch.role),x0*w+4,y0*h+13);
    }
    ctx.restore();
  }
}
