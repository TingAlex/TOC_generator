from pathlib import Path
from unittest.mock import patch
from test_library import SyntheticBase
from tocgen import library, onenote_blocks as on, split_plan


class OneNoteTests(SyntheticBase):
    def test_focus_matches_rendered_link_and_rejects_wrong_page(self):
        from urllib.parse import parse_qs,urlparse
        block=library._block(self.key,'003')[1]
        n=block['page_count']
        url=on._focus_link(self.key,block,n)
        self.assertEqual(parse_qs(urlparse(url).query),
                         dict(book=[self.key],block=[block['block_uid']],page=[str(n)]))
        with patch.object(on,'_bridge') as bridge:
            with self.assertRaises(ValueError):
                on.bind_and_open(self.key,'003',page=n+1)
            bridge.assert_not_called()

    def test_create_reuse_unbind_preserves_file(self):
        calls = []
        def bridge(action, **payload):
            calls.append(action)
            if action == 'create':
                self.assertTrue(all(Path(p).is_file() for p in payload['images']))
                Path(payload['path']).write_bytes(b'handwriting')
            return dict(ok=True)
        with patch.object(on, '_bridge', bridge):
            record = on.bind_and_open(self.key, '003')
            one = Path(record['one_path'])
            self.assertRegex(record['block_uid'], r'^blk_[0-9a-f]{16}$')
            self.assertEqual(calls, ['create'])
            on.bind_and_open(self.key, '003')
            on.open_binding(self.key, '003')
            on.open_binding(self.key, record['block_uid'])
            self.assertEqual(calls, ['create', 'open', 'open', 'open'])
            result = on.unbind_block(self.key, '003')
            self.assertEqual(result['retained_one_path'], str(one))
            self.assertIsNone(on.get_binding(self.key, '003'))
            self.assertEqual(one.read_bytes(), b'handwriting')
            # Loss of the ledger must still never overwrite the .one file.
            on.bind_and_open(self.key, '003')
            self.assertEqual(calls[-1], 'open')
            self.assertEqual(calls.count('create'), 1)

    def test_replan_shift_preserves_binding_and_migrates_legacy(self):
        with patch.object(on, '_bridge', side_effect=lambda action, **p: (
                Path(p['path']).write_bytes(b'notes') if action == 'create' else None, dict(ok=True))[1]):
            created = on.bind_and_open(self.key, '002')
            uid = created['block_uid']
        # Split item 2 ("齐次化极点极线") before "定值", shifting "定值" from 002 -> 003.
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][2].update(split=True, override=True)
        split_plan.save_plan(self.key, plan)

        detail = library.book_detail(self.key)
        by_title = {b['title']: b for b in detail['blocks']}
        self.assertEqual(by_title['齐次化极点极线']['block_id'], '002')
        self.assertIsNone(by_title['齐次化极点极线']['binding'])
        self.assertEqual(by_title['定值']['block_id'], '003')
        self.assertEqual(by_title['定值']['block_uid'], uid)
        self.assertEqual(by_title['定值']['binding']['one_path'], created['one_path'])
        shelf = library.plan_topic_shelf('定值')['books'][0]['matched_blocks']
        self.assertEqual(shelf[0]['block_id'], '003')
        self.assertEqual(shelf[0]['binding']['block_uid'], uid)
        with patch.object(on, '_bridge', return_value=dict(ok=True)) as bridge:
            opened = on.open_binding(self.key, '003')
            self.assertEqual(opened['one_path'], created['one_path'])
            bridge.assert_called_once()
            # New 002 has no binding and must not hijack 003's old binding.
            with self.assertRaises(FileNotFoundError):
                on.open_binding(self.key, '002')

    def test_legacy_migration_and_detached_binding_recovery(self):
        legacy_one = on.paths.onenote_blocks_dir() / 'legacy.one'
        legacy_one.parent.mkdir(parents=True, exist_ok=True)
        legacy_one.write_bytes(b'old-handwriting')
        on._save([dict(book_key=self.key, block_id='002', title='定值', book_title='测试',
                       topic='圆锥曲线', one_path=str(legacy_one), pdf_path='x.pdf',
                       page_count=1, created_at='2026-01-01T00:00:00+00:00', updated_at='2026-01-01T00:00:00+00:00')])
        with patch.object(on, '_bridge', return_value=dict(ok=True)):
            migrated = on.bind_and_open(self.key, '002')
        self.assertEqual(migrated['one_path'], str(legacy_one))
        self.assertEqual(migrated['created_at'], '2026-01-01T00:00:00+00:00')
        uid = migrated['block_uid']
        # Folding "定值" detaches the binding without destroying it; surface it in detached_bindings.
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][3].update(split=False, override=False)
        split_plan.save_plan(self.key, plan)
        detail = library.book_detail(self.key)
        self.assertEqual(len(detail['detached_bindings']), 1)
        self.assertEqual(detail['detached_bindings'][0]['block_uid'], uid)
        self.assertEqual(detail['detached_bindings'][0]['covered_by_block_id'], '002')
        res = on.unbind_block(self.key, uid)
        self.assertEqual(res['retained_one_path'], str(legacy_one))
        self.assertEqual(library.book_detail(self.key)['detached_bindings'], [])

    def test_unavailable_exports_pdf(self):
        with patch.object(on, '_bridge', side_effect=on.OneNoteUnavailable('桌面 OneNote 不可用')):
            self.assertFalse(on.available(refresh=True))
            with self.assertRaises(on.OneNoteUnavailable) as exc:
                on.bind_and_open(self.key, '003')
            self.assertTrue(Path(exc.exception.pdf_path).is_file())
            self.assertIsNone(on.get_binding(self.key, '003'))

    def test_invalid_ledger_paths_never_reach_bridge(self):
        for path in (Path(self.tmp.name) / 'outside.one', on.paths.onenote_blocks_dir() / 'wrong.txt'):
            path.parent.mkdir(exist_ok=True)
            path.touch()
            record = dict(book_key=self.key, block_id='003', one_path=str(path))
            with patch.object(on, 'load_bindings', return_value=[record]), patch.object(on, '_bridge') as bridge:
                for fn in (on.open_binding, on.bind_and_open):
                    with self.assertRaises(ValueError):
                        fn(self.key, '003')
                bridge.assert_not_called()

    def test_abnormal_bridge_response(self):
        for code, text in ((1, '{"ok":true,"available":true}'), (0, 'null')):
            with patch.object(on.subprocess, 'run', return_value=on.subprocess.CompletedProcess([], code, text, '')):
                self.assertFalse(on.available(refresh=True))

    def test_sta_bridge_arguments(self):
        import subprocess
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '{"ok":true,"available":true}', '')) as run:
            self.assertTrue(on.available(refresh=True))
            self.assertIn('-STA', run.call_args.args[0])
        with patch.object(subprocess, 'run', side_effect=FileNotFoundError('powershell')):
            self.assertFalse(on.available(refresh=True))

    def test_pages_and_verified_cross_book_answers(self):
        from tocgen import expert_db
        block=dict(block_id='003',block_uid='blk_a',pdf_start=5,printed_start=2,page_count=2)
        remote=dict(block_id='006',pdf_start=11,page_count=1)
        answer=dict(ans_book_key='answer',ans_unit_id='answer-a',ans_block_id='006',
                    ans_page=1,ans_book_title='配套答案',ans_regions=[dict(rel_page=1,pdf_page=11)])
        item=dict(review_status='confirmed',matched_answer=answer,regions=[dict(rel_page=1,pdf_page=5)],label='练习 1')
        rows=[dict(item,review_status='suspect',matched_answer=dict(answer,ans_unit_id='bad')),
              dict(item,regions=[dict(rel_page=2,pdf_page=7)],matched_answer=dict(answer,ans_unit_id='misaligned')),
              item,item]
        with patch.object(expert_db,'qa_review_book',return_value=dict(items=rows,total=len(rows))), \
             patch.object(library,'_block',return_value=('answer',remote,[])), \
             patch.object(library,'render_block_page',side_effect=[b'page1',b'page2']), \
             patch.object(library,'render_unit_image',return_value=b'answer') as render:
            images,layout=on._study_images(self.key,block,self.tmp.name)
        self.assertEqual([Path(i).read_bytes() for i in images],[b'page1',b'answer',b'page2'])
        render.assert_called_once_with('answer-a',dpi=150)
        self.assertIn('book=answer',layout[1]['link'])
        self.assertIn('page=2',layout[2]['link'])
        self.assertGreater(layout[0]['gap'],100)
