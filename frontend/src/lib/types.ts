export type Status='recheck'|'in_progress'|'not_started'|'done'|'archived'
export type StatusAction='done'|'reopen'|'archive'|'unarchive'
export interface BookSummary {book:string;status:Status;pages:number; confirmed:number;noted:number;new_pages:number;has_plan:boolean}
export interface BookDetail {book:string;status:Status;total_pages:number;page_toc:Record<string,string[]>;pages:PageItem[]}
export type Role=number|'common'|'none'
export type Rect=[number,number,number,number]
export interface PatchItem {rect:Rect;role:Role}
export interface Geometry {frame_x:number[];vlines:number[];cols:{top:number;bottom:number}[];hcuts:{col:number;y:number}[];owners:number[];patches:PatchItem[]}
export interface PageItem {
pdf_page:number;printed_page:number;landscape:boolean;page_width:number;page_height:number;can_exclude_next:boolean
sections:string[];boundaries:{page:number;title:string;same_page:boolean}[]
geometry:Geometry;auto_geometry:Geometry;confirmed:boolean;note:string;is_new:boolean;low_confidence:boolean;reasons:string[]
}
export interface PageUpdate {book:string;pdf_page:number;geometry?:Geometry;confirmed:boolean;note:string}
export interface PlanItem {page:number;orig_page?:number;title:string;level:number;orig_level:number;override:boolean|null;split:boolean;pdf_page?:number}
export interface SplitPlan {book:string;offset:number;total_pages:number;has_saved_plan:boolean;base_level:number;skip_same_page_parent?:boolean;overlap_keys:[number,string][];items:PlanItem[]}
export interface PlanCard {frontmatter:boolean;splitIndex:number|null;number?:number;parentIndices:number[];childIndices:number[];indices:number[];startPage:number;endPage:number;pages:number}
export interface PlanStats {pdfCount:number;averagePages:number;boundaryPages:number}
export interface PlanResponse {plan:SplitPlan;book_detail:BookDetail;book_summary:BookSummary}
export interface Point {x:number;y:number}
export interface Pointer extends Point {w:number;h:number}
export interface Guide {kind:'h'|'v'|'top'|'bottom'|'x';i:number;col?:number;v:number;a:number;b:number}
export interface PatchHit {kind:'p';i:number;handle:string}
export type Selection=Pick<Guide|PatchHit,'kind'|'i'>
export interface Block {c:number;x0:number;y0:number;x1:number;y1:number;owner:number;i:number}
export interface MaskSpec {pdf1_last:Rect[];pdf2_first:Rect[]}
