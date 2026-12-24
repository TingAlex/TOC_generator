import {hubUrl} from './hubUrl'
import {libraryApi} from './libraryApi'
import type {StudyItem} from '../composables/useStudyItems'

// Open while the user click is active, before fetching the answer's book.
export function lessonWindow(){
  const tab=window.open('about:blank','_blank')
  if(tab)tab.opener=null
  return tab
}

export async function sendLesson(item:StudyItem,tab:Window|null){
  const id=item.id+'_v'+item.updated
  const url=hubUrl('/bank/mine?clip='+encodeURIComponent('clip_'+id))
  await libraryApi.publishStudy([{...item,id}])
  if(tab&&!tab.closed)tab.location.replace(url.href)
  return url.href
}
