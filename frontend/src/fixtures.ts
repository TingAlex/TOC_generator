import type {BookSummary,BookDetail,PageItem,SplitPlan,Geometry,Status} from './lib/types'
import {recomputePlanSplits} from './lib/splitPlan'
export const geometry=():Geometry=>({frame_x:[0,1],cols:[{top:.1,bottom:.9}],hcuts:[],vlines:[],patches:[],owners:[0]})
export function page(n=1):PageItem{return {
pdf_page:n,printed_page:n-1,landscape:false,page_width:500,page_height:800,can_exclude_next:true,
sections:['前节','后节'],boundaries:[{page:n-1,title:'后节',same_page:false}],
geometry:{...geometry(),owners:[0,1],hcuts:[{col:0,y:.5}]},auto_geometry:geometry(),confirmed:false,note:n===1?'检查':'',is_new:n===2,low_confidence:true,reasons:[]}}
export const detail=(book='甲'):BookDetail=>({book,status:'not_started',total_pages:8,page_toc:{3:['第三节']},pages:[page(),page(2)]})
export const summary=(book='甲',status:Status='not_started'):BookSummary=>({book,status,pages:2,confirmed:0,noted:1,new_pages:1,has_plan:true})
export const plan=(book='甲'):SplitPlan=>({book,base_level:2,total_pages:8,offset:1,overlap_keys:[],has_saved_plan:false,
items:recomputePlanSplits([{level:1,title:'第一章',page:1},{level:2,title:'知识点一',page:2},{level:2,title:'知识点二',page:3},{level:2,title:'题型一',page:4}],2)})
