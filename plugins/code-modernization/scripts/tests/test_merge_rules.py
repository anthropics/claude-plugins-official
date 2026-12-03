import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_extract_workflow import extract, rule, shards  # noqa: E402
from test_rules_tools import load, run, write  # noqa: E402

A, B = {'name': 'A', 'files': ['a.sql']}, {'name': 'B', 'files': ['b.sql']}


def result(confirmed=(), covered=(), rerun=(), unverified=(), **more):
    stats = {'agents': 10, 'modules': len(covered) + len(rerun), 'batches': 1, 'depth': 'standard', 'skippedModules': [], 'failedModules': [],
             'droppedModules': [], 'skippedPhases': [], **more.pop('stats', {})}
    return {'system': 's', 'mode': 'modules', 'confirmedRules': list(confirmed), 'coveredModules': list(covered), 'rerunModules': list(rerun),
            'unverifiedRules': list(unverified), 'rejectedRules': [], 'foldedRules': [], 'dataObjects': [], 'injectionFlags': [], 'stats': stats, **more}


class MergeTests(unittest.TestCase):
    def merge(self, saved, new):
        with tempfile.TemporaryDirectory() as ws:
            write(ws, 'analysis/s/rules_result.json', json.dumps(saved))
            write(ws, 'new.json', json.dumps(new))
            done = run('merge_rules.py', 's', os.path.join(ws, 'new.json'), '--workspace', ws)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse(os.path.exists(os.path.join(ws, 'new.json')), 'a merged file is not merged twice')
            merged = load(os.path.join(ws, 'analysis/s/rules_result.json'))
            self.assertEqual(run('render_rules.py', 's', '--workspace', ws).returncode, 0)
            with open(os.path.join(ws, 'analysis/s/BUSINESS_RULES.md'), encoding='utf-8') as handle:
                self.text = handle.read()
            return merged

    def names(self, merged, field='confirmedRules'):
        return [r['name'] for r in merged[field]]

    def test_a_shard_extracted_and_judged_in_full_replaces_its_saved_rules(self):
        saved = result([rule('Old', 'legacy/s/a.sql:1-5'), rule('Other', 'b.sql:1')], [B], [A], [rule('Open', 'a.sql:9')])
        merged = self.merge(saved, result([rule('New', 'a.sql:1-5'), rule('New 2', 'a.sql:9-12')], [A]))
        self.assertEqual(self.names(merged), ['Other', 'New', 'New 2'])
        self.assertEqual((merged['unverifiedRules'], merged['rerunModules']), ([], []))
        self.assertEqual((merged['stats']['confirmed'], merged['stats']['agents'], merged['stats']['modules']), (3, 20, 2))

    def test_a_failed_re_run_keeps_every_saved_rule(self):
        saved = result([rule('Old', 'a.sql:1-5')], [B], [A], [rule('Open', 'a.sql:9')])
        merged = self.merge(saved, result([], [], [A], stats={'failedModules': ['A']}))
        self.assertEqual((self.names(merged), self.names(merged, 'unverifiedRules'), merged['rerunModules']), (['Old'], ['Open'], [A]))
        self.assertEqual(merged['stats']['failedModules'], ['A'])

    def test_a_capped_re_run_adds_only_rules_at_other_lines(self):
        saved = result([rule('Old', 'a.sql:1-5')], [], [A], [rule('Open', 'a.sql:9'), rule('Far', 'a.sql:80')])
        new = result([rule('Old, renamed', 'a.sql:2-6'), rule('Added', 'a.sql:9-12')], [], [A], [rule('Old', 'a.sql:1-5'), rule('Cut', 'a.sql:40')])
        merged = self.merge(saved, new)
        self.assertEqual(self.names(merged), ['Old', 'Added'])
        self.assertEqual(self.names(merged, 'unverifiedRules'), ['Far', 'Cut'])      # a confirmed rule never becomes unverified
        self.assertEqual(merged['rerunModules'], [A])

    def test_a_re_run_that_found_fewer_rules_replaces_nothing(self):
        saved = result([rule(f'Old {i}', f'a.sql:{10 * i + 1}') for i in range(4)], [], [A], [rule('Open', 'a.sql:99')])
        merged = self.merge(saved, result([rule('New', 'a.sql:1'), rule('More', 'a.sql:70')], [A]))
        self.assertEqual(self.names(merged), ['Old 0', 'Old 1', 'Old 2', 'Old 3', 'More'])
        self.assertEqual((merged['rerunModules'], self.names(merged, 'unverifiedRules')), ([], ['Open']))
        self.assertEqual(self.names(self.merge(saved, result([], [A]))), ['Old 0', 'Old 1', 'Old 2', 'Old 3'])

    def test_a_new_rule_that_is_left_out_does_not_count_for_a_replacement(self):
        part = {'name': 'a:901-1800', 'files': ['a.sql'], 'lines': [901, 1800]}
        saved = result([rule('First', 'a.sql:895-905'), rule('Old', 'a.sql:950')], [], [part])
        self.assertEqual(self.names(self.merge(saved, result([rule('First', 'a.sql:901-905')], [part]))), ['First', 'Old'])
        saved = result([rule('Cap', 'a.sql:1-5'), rule('Floor', 'b.sql:1-9'), rule('Ceil', 'b.sql:50'), rule('Round', 'b.sql:90')], [], [A, B])
        merged = self.merge(saved, result([rule('Cap limit', 'b.sql:2-6 ; also a.sql:1-5')], [A, B]))
        self.assertEqual(self.names(merged), ['Cap', 'Floor', 'Ceil', 'Round'])

    def test_a_candidate_stays_listed_until_the_new_run_judges_its_lines(self):
        saved = result([], [], [A], [rule('Refuted', 'a.sql:5'), rule('Confirmed', 'a.sql:20-30'), rule('Missed', 'a.sql:60')])
        merged = self.merge(saved, result([rule('Renamed', 'a.sql:25')], [A], rejectedRules=[rule('Other', 'a.sql:4-6')]))
        self.assertEqual((self.names(merged), self.names(merged, 'unverifiedRules')), (['Renamed'], ['Missed']))
        self.assertIn('Missed (a.sql:60)', self.text)

    def test_shards_still_to_run_are_shown_when_nothing_else_is_open(self):
        merged = self.merge(result([rule('Old', 'a.sql:1-5')], [], [A], [rule('Open', 'a.sql:9')]), result([rule('New', 'a.sql:9')], [], [A], [rule('Old', 'a.sql:1-5')]))
        self.assertEqual(merged['unverifiedRules'], [])
        self.assertIn('follow-up run for the 1 affected shard(s)', self.text)

    def test_a_citation_in_code_that_was_not_run_again_survives(self):
        saved = result([rule('Cap', 'a.sql:1-5 ; also b.sql:7-9 ; also a.sql:30 ; also c.sql:2')], [B], [A],
                       foldedRules=[{'name': 'Cap (b)', 'source': 'b.sql:7-9', 'into': 'Cap'}, {'name': 'Cap (c)', 'source': 'c.sql:2', 'into': 'Cap'}])
        merged = self.merge(saved, result([rule('Limit', 'a.sql:1-5'), rule('Limit 2', 'a.sql:30')], [A]))
        self.assertEqual([r['source'] for r in merged['confirmedRules']], ['b.sql:7-9 ; also c.sql:2', 'a.sql:1-5', 'a.sql:30'])
        self.assertEqual([f['name'] for f in merged['foldedRules']], ['Cap (c)'])
        self.assertIn('**Source:** `b.sql:7-9`\n**Also cited:** c.sql:2', self.text)

    def test_only_the_lines_that_were_run_again_are_replaced(self):
        part = {'name': 'a:901-1800', 'files': ['a.sql'], 'lines': [901, 1800]}
        saved = result([rule('First', 'a.sql:895-905'), rule('Old', 'a.sql:901'), rule('Whole', 'a.sql')], [], [part])
        merged = self.merge(saved, result([rule('New', 'a.sql:901-902'), rule('First', 'a.sql:899-903')], [part]))
        self.assertEqual(self.names(merged), ['First', 'Whole', 'New'])

    def test_gaps_the_new_run_did_not_close_are_kept(self):
        c = {'name': 'C', 'files': ['c.sql']}
        saved = result([rule('Old', 'a.sql:1')], [], [A, B, c], [rule('Open', 'b.sql:3')], injectionFlags=['a.sql:5'], dataObjects=[],
                       stats={'skippedModules': ['A', 'C'], 'failedModules': ['B'], 'droppedModules': ['#4: missing or empty name', 'A: no usable files'],
                              'skippedPhases': ['P0 panel ran for 1 of 3 P0 rules (x)', 'DTO catalog not run (x)', 'extraction stopped with 2 of 3 modules left: x']})
        new = result([rule('New', 'a.sql:1')], [A], [], injectionFlags=['a.sql:5', 'c.sql:8'],
                     dataObjects=[{'name': 'Account', 'source': 'a.sql:1', 'fields': []}], stats={'skippedPhases': ['P0 panel ran for 2 of 4 P0 rules (x)']})
        merged = self.merge(saved, new)
        stats = merged['stats']
        self.assertEqual(merged['rerunModules'], [B, c])
        self.assertEqual((stats['skippedModules'], stats['failedModules'], stats['droppedModules']), (['C'], ['B'], ['#4: missing or empty name']))
        self.assertEqual(stats['skippedPhases'], ['P0 panel ran for 1 of 3 P0 rules (x)', 'extraction stopped with 2 of 3 modules left: x',
                                                  'P0 panel ran for 2 of 4 P0 rules (x)'])
        self.assertEqual(merged['injectionFlags'], ['a.sql:5', 'c.sql:8'])
        self.assertEqual(self.names(merged, 'unverifiedRules'), ['Open'])
        text = self.text
        again = self.merge(merged, result([], [], [B, c], stats={'skippedModules': ['B', 'C'], 'skippedPhases': ['extraction stopped with 2 of 2 modules left: y']}))
        self.assertEqual([p for p in again['stats']['skippedPhases'] if p.startswith('extraction')], ['extraction stopped with 2 of 2 modules left: y'])
        self.assertEqual(again['stats']['skippedModules'], ['B', 'C'])
        for shown in ('P0 panel ran for 1 of 3', 'missing or empty name', 'c.sql:8'):
            self.assertIn(shown, text)

    def test_the_parts_of_a_large_job_add_up(self):
        saved = result([rule('One', 'a.sql:1-5')], [A], dataObjects=[{'name': 'Account', 'source': 'a.sql:1', 'fields': [], 'consumedBy': ['One']}])
        new = result([rule('One', 'a.sql:3'), rule('Two', 'b.sql:3')], [B], stats={'depth': 'thorough'},
                     dataObjects=[{'name': 'account', 'source': 'legacy/s/a.sql:1-20', 'fields': [{'name': 'id', 'type': 'int'}], 'consumedBy': ['Two']}])
        merged = self.merge(saved, new)
        self.assertEqual(self.names(merged), ['One', 'Two'])
        self.assertEqual([(len(o['fields']), o['consumedBy']) for o in merged['dataObjects']], [(1, ['One', 'Two'])])
        self.assertEqual((merged['stats']['modules'], merged['stats']['depth']), (2, 'standard, thorough'))
        self.assertEqual(self.merge(merged, result(stats={'depth': 'thorough'}))['stats']['depth'], 'standard, thorough')

    def test_a_whole_system_run_that_was_cut_is_finished_shard_by_shard(self):
        saved = result([rule('Old', 'a.sql:1'), rule('Extra', 'z.inc:4')], unverified=[rule('Open', 'a.sql:9')], mode='lenses')
        merged = self.merge(saved, result([rule('New', 'a.sql:1'), rule('New 2', 'a.sql:9')], [A]))
        self.assertEqual((self.names(merged), merged['unverifiedRules']), (['Extra', 'New', 'New 2'], []))

    def test_names_are_compared_as_the_workflow_compares_them(self):
        saved = result([rule('Fee > 100', 'a.sql:1-9'), rule('金額', 'a.sql')], [B])
        merged = self.merge(saved, result([rule('fee >  100!', 'b.sql:1'), rule('FEE (> 100)', 'a.sql'), rule('Fee < 100', 'a.sql'), rule('数量', 'a.sql')], [B]))
        self.assertEqual(self.names(merged), ['Fee > 100', '金額', 'fee >  100!', 'Fee < 100', '数量'])

    def test_a_bad_file_changes_nothing(self):
        with tempfile.TemporaryDirectory() as ws:
            write(ws, 'analysis/s/rules_result.json', json.dumps(result([rule('Old', 'a.sql:1')])))
            for text in ('not json', '[]', '{"rules": []}'):
                write(ws, 'new.json', text)
                self.assertEqual(run('merge_rules.py', 's', os.path.join(ws, 'new.json'), '--workspace', ws).returncode, 1)
            self.assertEqual(run('merge_rules.py', 's', os.path.join(ws, 'missing.json'), '--workspace', ws).returncode, 1)
            self.assertEqual(run('merge_rules.py', 's').returncode, 2)
            self.assertEqual(load(os.path.join(ws, 'analysis/s/rules_result.json'))['confirmedRules'][0]['name'], 'Old')

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_follow_ups_of_a_limited_run_finish_the_system(self):
        modules, found = shards(12, 20, 3, 40, 8, 25, 0, 9)
        saved = extract([], modules=modules, byModule=found, args={'maxAgents': 60})
        agents = len(saved['calls'])
        for _ in range(12):
            if not saved['rerunModules']:
                break
            before = {(r['name'], r['source']) for r in saved['confirmedRules']}
            new = extract([], modules=saved['rerunModules'], byModule=found, args={'maxAgents': 90})
            agents += len(new['calls'])
            saved = self.merge(saved, new)
            self.assertLessEqual(before, {(r['name'], r['source']) for r in saved['confirmedRules']})
        self.assertEqual((saved['rerunModules'], saved['unverifiedRules']), ([], []))
        self.assertEqual(sorted(self.names(saved)), sorted(r['name'] for rules in found.values() for r in rules))
        self.assertEqual((saved['stats']['agents'], saved['stats']['modules'], saved['stats']['skippedModules']), (agents, 8, []))


if __name__ == '__main__':
    unittest.main()
