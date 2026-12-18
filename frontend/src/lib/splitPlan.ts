import type {PlanItem, SplitPlan, PlanCard, PlanStats} from './types.ts'
import {clamp,cloneData} from './geometry.ts'
const headingPatterns:[string,RegExp][] = [
  ["第X章", /^第[一二三四五六七八九十百千\d]+章/],
  // 课时 must precede the broader 第X课 classifier.
  ["第X课时", /^第\s*\d+\s*课时/],
  ["第X节/讲/课/§", /^(第[一二三四五六七八九十百千\d]+[节讲课]|§\s*\d)/],
  ["专题/重难点/微专题", /^(专题|微专题|重难点|核心|突破)/],
  ["知识点X", /^知识点/],
  ["一、二、三、", /^[一二三四五六七八九十]+、/],
  ["1.1.1", /^\d+\.\d+\.\d+/],
  ["1.1", /^\d+\.\d+(?!\d)/],
  ["1. 2. 3.", /^\d+[.、\s]/],
  ["(1) (2) / ① ②", /^[（(]\d+[)）]|^[①②③④⑤⑥⑦⑧⑨⑩]/],
  ["题型/考点/储备/方法", /^(题型|考点|储备|方法|策略|归纳|典例|变式|训练|例\s*\d)/],
];
export function classifyHeadingPattern(title:string) {
  return headingPatterns.find(([, re]) => re.test(title.trim()))?.[0] || "其他";
}

type Heading=Pick<PlanItem,'level'|'title'|'page'> & Partial<PlanItem>
export function recomputePlanSplits(items:Heading[],baseLevel:number,skipSamePageParent=true):PlanItem[]{
  const result:PlanItem[] = items.map(e => {
    const row:PlanItem = {...e, orig_level: e.orig_level ?? e.level, override: e.override ?? null, split:e.split??false};
    if (e.orig_page === undefined || e.orig_page === e.page) delete row.orig_page;
    return row;
  });
  let nextCandidate = null;
  for (let i = result.length - 1; i >= 0; i--) {
    const e = result[i], candidate = typeof e.override === "boolean" ? e.override : e.level <= baseLevel;
    e.split = candidate;
    if (e.override === null && candidate && skipSamePageParent && nextCandidate &&
        nextCandidate.page === e.page && nextCandidate.level > e.level) e.split = false;
    // Python tracks the candidate even when a same-page parent is suppressed.
    if (candidate) nextCandidate = e;
  }
  return result;
}
export function changePlan(p:SplitPlan, fn:(draft:SplitPlan)=>void) {
  const draft = cloneData(p);
  fn(draft);
  draft.items=recomputePlanSplits(draft.items,draft.base_level,draft.skip_same_page_parent);
  if (!draft.items.some(e => e.split)) return false;
  if (JSON.stringify(draft) === JSON.stringify(p)) return false;
  Object.assign(p, draft);
  return true;
}
export function indentPlanRows(p:SplitPlan, indices:Iterable<number>, delta:number) {
  return changePlan(p, draft => {
    for (const i of new Set(indices)) {
      const e = draft.items[i];
      if (!e) continue;
      const level = clamp(e.level + delta, 1, 4);
      if (level !== e.level) { e.level = level; e.override = null; }
    }
  });
}
export function shiftPlanPages(p:SplitPlan, indices:Iterable<number>, delta:-1|1) {
  const ordered = [...new Set(indices)].filter(i => p.items[i]).sort((a, b) => delta < 0 ? a - b : b - a);
  if (!ordered.length) return false;
  return changePlan(p, draft => {
    for (const i of ordered) {
      const e = draft.items[i];
      const next = e.page + delta;
      const pdf = next + draft.offset;
      if (pdf < 1 || pdf > draft.total_pages) continue;
      if (delta < 0 && i > 0 && next < draft.items[i - 1].page) continue;
      if (delta > 0 && i < draft.items.length - 1 && next > draft.items[i + 1].page) continue;
      const orig = e.orig_page ?? e.page;
      e.page = next;
      if (e.pdf_page !== undefined) e.pdf_page = pdf;
      if (next === orig) delete e.orig_page;
      else e.orig_page = orig;
    }
  });
}
export function togglePlanSplit(p:SplitPlan, indices:Iterable<number>) {
  const rows = [...new Set(indices)].filter(i => p.items[i]);
  if (!rows.length) return false;
  const split = rows.filter(i => p.items[i].split).length <= rows.length / 2;
  return changePlan(p, draft => rows.forEach(i => draft.items[i].override = split));
}
export function planOverlapAt(p:SplitPlan, index:number) {
  const item = p.items[index], titles = new Set([item.title]);
  // Match effective_entries' strictly higher-level same-page parents (backward) and folded subitems (forward).
  let minLevel = item.level;
  for (let i = index - 1; i >= 0; i--) {
    const e = p.items[i];
    if (e.split || e.page !== item.page || e.level >= minLevel) break;
    titles.add(e.title);
    minLevel = e.level;
  }
  for (let i = index + 1; i < p.items.length; i++) {
    const e = p.items[i];
    if (e.split || e.page !== item.page) break;
    titles.add(e.title);
  }
  return (p.overlap_keys || []).some(([page, title]) => page === item.page && titles.has(title));
}
export function computePlanCards(p:SplitPlan):PlanCard[] {
  const splitIndices = p.items.map((item, i) => (item.split ? i : -1)).filter(i => i >= 0);
  if (!splitIndices.length) return [];
  const attached = new Set();
  const splitMeta = splitIndices.map(splitIdx => {
    const startPage = p.items[splitIdx].page, parents:number[] = [];
    let minLevel = p.items[splitIdx].level;
    // Only strictly higher-level (smaller level number) preceding items on the same page are parent context.
    for (let j = splitIdx - 1; j >= 0; j--) {
      const e = p.items[j];
      if (e.split || e.page !== startPage || attached.has(j) || e.level >= minLevel) break;
      parents.unshift(j);
      attached.add(j);
      minLevel = e.level;
    }
    attached.add(splitIdx);
    return {splitIndex: splitIdx, parentIndices: parents, childIndices: [] as number[]};
  });
  const cardByIndex = new Map(splitMeta.map(m => [m.splitIndex, m])), frontIndices:number[] = [];
  let current:typeof splitMeta[number]|undefined;
  p.items.forEach((item, i) => {
    if (cardByIndex.has(i)) current = cardByIndex.get(i);
    else if (!attached.has(i)) {
      if (!current) frontIndices.push(i);
      else current.childIndices.push(i);
    }
  });
  const cards:PlanCard[] = [];
  if (frontIndices.length) {
    const fp = p.items[frontIndices[0]].page;
    const fe = Math.max(fp, p.items[splitIndices[0]].page - 1);
    cards.push({frontmatter: true, splitIndex: null, parentIndices: [], childIndices: frontIndices,
      indices: frontIndices, startPage: fp, endPage: fe, pages: Math.max(0, fe - fp + 1)});
  }
  splitMeta.forEach((m, i) => {
    const startPage = p.items[m.splitIndex].page, next = splitMeta[i + 1]?.splitIndex;
    let endPage = next === undefined ? p.total_pages - p.offset :
      p.items[next].page === startPage ? startPage :
      p.items[next].page - (planOverlapAt(p, next) ? 0 : 1);
    endPage = Math.min(endPage, p.total_pages - p.offset);
    if(startPage+p.offset<1||endPage<startPage)return;
    cards.push({frontmatter: false, number: i + 1, splitIndex: m.splitIndex,
      parentIndices: m.parentIndices, childIndices: m.childIndices,
      indices: [...m.parentIndices, m.splitIndex, ...m.childIndices],
      startPage, endPage, pages: Math.max(0, endPage - startPage + 1)});
  });
  return cards;
}
export function foldShortCards(p:SplitPlan, maxPages:number) {
  const targets = computePlanCards(p).filter(c => !c.frontmatter && c.number! > 1 && c.pages <= maxPages);
  if (!targets.length) return false;
  return changePlan(p, draft => targets.forEach(c => draft.items[c.splitIndex!].override = false));
}
export function computePlanStats(p:SplitPlan):PlanStats {
  const emitted = p.items.map((e, i) => e.split ? i : -1).filter(i => i >= 0), review = new Set();
  emitted.forEach((index, i) => {
    const e = p.items[index];
    if ((i > 0 && p.items[emitted[i - 1]].page === e.page) || planOverlapAt(p, index))
      review.add(e.pdf_page ?? e.page + p.offset);
  });
  return {pdfCount: emitted.length, averagePages: emitted.length ? (p.total_pages - p.offset) / emitted.length : 0,
    boundaryPages: review.size};
}
