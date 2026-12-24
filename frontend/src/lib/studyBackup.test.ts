import {it,expect} from 'vitest'
import {backup,restore} from './studyBackup'
it('round-trips cross-page selections without overriding local edits',()=>{
  const part={block:{book_key:'几何',block_uid:'blk_test',page_count:5,printed_start:10},n:1,printed:10,box:{x:.1234567,y:.2,w:.1,h:.4}}
  const item={id:'test',title:'例题',kind:'例题',note:'中文',updated:10,parts:[part,{...part,n:2,printed:11}]}
  const key='tocgen.study.item.v1.test'
  localStorage.setItem(key,JSON.stringify(item))
  const file=backup()
  localStorage.removeItem(key)
  expect(restore(file)).toEqual({inserted:1,skipped:0})
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual(item)
  localStorage.setItem(key,JSON.stringify({...item,note:'保留'}))
  expect(restore(file).skipped).toBe(1)
  expect(JSON.parse(localStorage.getItem(key)!).note).toBe('保留')
  expect(()=>restore(file.replace('0.1234567','1.5'))).toThrow()
  localStorage.removeItem(key)
})
