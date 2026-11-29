"""Regression tests for verified native-plugin reuse and exact skill bundling."""
import copy,hashlib,json,sys,unittest,zipfile
from pathlib import Path
import test_sync_suite as base
suite=base.suite
LINK_MODE=base.LINK_MODE

class NativePluginTests(unittest.TestCase):
 apply=base.SuiteTests.apply
 snapshot=base.SuiteTests.snapshot
 tearDown=base.SuiteTests.tearDown
 def setUp(self):
  base.SuiteTests.setUp(self);self.home=self.root/'home';self.home.mkdir();self.plugin=self.root/'marketplace';(self.plugin/'.claude-plugin').mkdir(parents=True)
  self.published=self.plugin/'skills/sample';self.published.mkdir(parents=True);(self.published/'SKILL.md').write_text('---\nname: sample\ndescription: published fixture\n---\n',encoding='utf-8')
  (self.plugin/'.claude-plugin/plugin.json').write_text(json.dumps({'name':'fixture-plugin','version':'1.0','skills':['./skills/sample']}),encoding='utf-8')
  (self.home/'.claude').mkdir();self.settings=self.home/'.claude/settings.json'
  self.settings.write_text(json.dumps({'enabledPlugins':{'fixture-plugin@fixture':True},'extraKnownMarketplaces':{'fixture':{'source':{'source':'directory','path':str(self.plugin)}}}}),encoding='utf-8')
  self.manifest['skills'][0]['native_plugin']='fixture-plugin'
 def native_plan(self,target='claude'):
  return suite.build_install_plan(self.manifest,self.values,target,config=self.config,skills_dir=self.skills,home=self.home)
 def test_enabled_verified_plugin_reused_without_links(self):
  p=self.native_plan();r=self.apply(p)
  self.assertFalse((self.skills/'sample').exists());self.assertEqual(p.links[0].provider,'fixture-plugin');self.assertEqual(p.links[0].action,'unchanged')
  self.assertTrue(any(s.get('provided_by')=='fixture-plugin' for s in r['skills']))
  before=self.snapshot();self.assertEqual(self.apply(self.native_plan())['status'],'unchanged');self.assertEqual(before,self.snapshot())
 def test_disabled_plugin_installs_files(self):
  self.settings.write_text(json.dumps({'enabledPlugins':{'fixture-plugin@fixture':False}}))
  self.apply(self.native_plan());self.assertTrue((self.skills/'sample/SKILL.md').is_file())
 def test_missing_plugin_metadata_cannot_claim_provided(self):
  (self.plugin/'.claude-plugin/plugin.json').unlink()
  with self.assertRaises(suite.SuiteError):self.native_plan()
 def test_enabled_plugin_and_existing_file_is_rejected(self):
  (self.skills/'sample').mkdir(parents=True)
  before=self.snapshot()
  with self.assertRaises(suite.SuiteError):self.native_plan()
  self.assertEqual(before,self.snapshot())
 def test_codex_does_not_skip_for_claude_plugin(self):
  self.apply(self.native_plan('codex'));self.assertTrue((self.skills/'sample/SKILL.md').is_file())
 def test_invalid_native_plugin_metadata_refused(self):
  for invalid in [True,'../bad','',{}]:
   with self.subTest(value=str(invalid)):
    m=copy.deepcopy(self.manifest);m['skills'][0]['native_plugin']=invalid
    with self.assertRaises(suite.SuiteError):suite.validate_manifest(m)
 def test_native_manifest_without_installed_plugin_falls_back(self):
  self.settings.unlink();self.apply(self.native_plan());self.assertTrue((self.skills/'sample/SKILL.md').is_file())
 def test_bundle_excludes_independent_nested_skill(self):
  child=self.source/'other-skill';child.mkdir();(child/'SKILL.md').write_text('name: unrelated')
  (self.source/'references').mkdir();(self.source/'references/help.md').write_text('keep support')
  output=self.root/'published.zip';plan=suite.build_bundle_plan(self.manifest,self.values,output);suite.write_bundle(plan)
  with zipfile.ZipFile(output) as z:
   self.assertIn('skills/sample/references/help.md',z.namelist());self.assertNotIn('skills/sample/other-skill/SKILL.md',z.namelist())
   self.assertEqual(json.loads(z.read('manifest.yaml'))['skills'][0]['native_plugin'],'fixture-plugin')

if __name__=='__main__':unittest.main()
