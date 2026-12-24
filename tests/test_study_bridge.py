from test_library import SyntheticBase
from tocgen import study_bridge, library, paths
import fitz


class BridgeTests(SyntheticBase):
    def test_anchors(self):
        block = library._layout(self.key)[0][0]
        source = paths.source_pdf(self.key)
        sha = study_bridge.fingerprint(source)
        part = dict(block=dict(book_key=self.key, book_title='测试', block_uid=block['block_uid']),
                    n=1,printed=block['printed_start'])
        box=dict(x=.1,y=.2,w=.5,h=.4)
        item=dict(id='test',title='例',note='备注',kind='例题',updated=1000,parts=[part,dict(part,box=box)])
        item['answers']=[dict(part,box=box)]
        clip=study_bridge.to_clip(item)
        self.assertEqual(clip['answer_anchors'][0]['box'],[.1,.2,.5,.4])
        self.assertEqual(len(clip['anchors']),2)
        self.assertEqual(clip['anchors'][1]['box'],[.1,.2,.5,.4])
        params=dict(book=[self.key],page=[str(block['pdf_start'])],box=['.1,.2,.5,.4'],sha256=[sha])
        image=fitz.Pixmap(study_bridge.render(params))
        self.assertEqual((image.width,image.height),(125,100))
        self.assertEqual(study_bridge.fingerprint(source),sha)
        with self.assertRaises(ValueError):
            study_bridge.render(dict(params,sha256=['0'*64]))
        with self.assertRaises(ValueError):
            study_bridge.render(dict(params,box=['.1,.2,nan,.4']))
        part['printed']+=1
        with self.assertRaises(ValueError):
            study_bridge.to_clip(item)

    def test_auto_crop_finds_gap_before_next_line(self):
        with fitz.open() as doc:
            page = doc.new_page(width=400, height=800)
            for y in [182, 195, 201, 236, 251]:
                page.draw_rect(fitz.Rect(90,y,120,y+3), fill=(0,0,0))
            rect = library._readable_unit_rect(page,[.2,.25,.6,.295])
            self.assertTrue(185 < rect.y0 < 195, rect)
            self.assertTrue(239 < rect.y1 < 251, rect)

    def test_legacy_ocr_requires_unique_unchanged_anchor(self):
        from unittest.mock import patch
        block = library._layout(self.key)[0][0]
        page = block['pdf_start']
        a=dict(book_key=self.key,block_id=block['block_id'],page=page,rel_page=1,
               sha256=study_bridge.fingerprint(paths.source_pdf(self.key)),box=[.1,.2,.3,.4])
        unit=dict(md_text='example',regions=[dict(pdf_page=page,bbox_norm=[.1,.2,.4,.6])])
        with patch('tocgen.expert_db.list_block_units',return_value=[unit]) as lookup:
            self.assertEqual(study_bridge.read_saved_ocr([a],'answer'),'example')
            self.assertEqual(study_bridge.read_saved_ocr([dict(a,box=[.2,.2,.3,.4])],'answer'),'')
            lookup.return_value=[unit,unit]
            self.assertEqual(study_bridge.read_saved_ocr([a],'answer'),'')
            with self.assertRaises(ValueError):
                study_bridge.read_saved_ocr([dict(a,sha256='0'*64)],'answer')
