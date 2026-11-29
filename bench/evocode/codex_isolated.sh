#!/usr/bin/env python3
# Preserves CODEX_CODE_MODE_STORE_LOAD for the bundled patched executable.
import os,sys,pathlib,json
root=pathlib.Path(__file__).resolve().parent
# The prototype sits beside this wrapper (screen.py: OURS_ROOT), not in /private/tmp, which macOS clears.
OURS=str(root/'ours-166c433f-darwin-arm64')
if sys.argv[1:]==['--version']:
 os.execv(OURS+'/codex/bin/codex',['codex','--version'])
home=pathlib.Path(os.environ['CODEX_HOME'])
if not home.resolve().is_relative_to(root):raise RuntimeError('Expected a private experiment CODEX_HOME')
tmp=home.parent.parent/'workspace'/'.tmp';tmp.mkdir(parents=True,exist_ok=True)
os.environ['TMPDIR']=str(tmp)
os.environ['TMPPREFIX']=str(tmp/'zsh')
p=home/'config.toml';s=p.read_text() if p.exists() else ''
s=s.split('# INTEGRATION READ BOUNDARY')[0]
s='\n'.join(line for line in s.splitlines() if not line.startswith(('sandbox_mode =','default_permissions =','model_provider = "capture"','approval_policy =')))
s='approval_policy = "on-request"\ndefault_permissions = "integration"\n'+s+'\n# INTEGRATION READ BOUNDARY\n[permissions.integration]\nextends = ":workspace"\n[permissions.integration.filesystem]\n":root" = "deny"\n":minimal" = "read"\n":slash_tmp" = "deny"\n"'+OURS+'" = "read"\n"/Library/Frameworks/Python.framework" = "read"\n[permissions.integration.network]\nenabled = false\n'
if os.environ.get('BASELINE_CAPTURE_URL'):
 if 'model_provider = "context-hook"' in s:raise RuntimeError('Do not replace the prototype context hook')
 s='model_provider = "capture"\n'+s
 s+='\n[model_providers.capture]\nname = "OpenAI recording gateway"\nbase_url = "'+os.environ['BASELINE_CAPTURE_URL']+'"\nwire_api = "responses"\nrequires_openai_auth = true\nsupports_websockets = false\n'
s+='\n[permissions.integration.filesystem."'+str(home.parent.parent/'trace')+'"]\n"." = "read"\n'
p.write_text(s)
a=sys.argv[1:];out=[];i=0
with (home.parent/'wrapper_invocations.jsonl').open('a') as log:log.write(json.dumps(a)+'\n')
while i<len(a):
 if a[i] in ('--sandbox','-s'):i+=2;continue
 if a[i] in ('--config','-c') and i+1<len(a) and a[i+1].startswith('approval_policy='):
  out.extend([a[i],'approval_policy="on-request"']);i+=2;continue
 if a[i] in ('--ask-for-approval','-a'):
  out.extend([a[i],'on-request']);i+=2;continue
 out.append(a[i]);i+=1
os.execv(OURS+'/codex/bin/codex',['codex',*out])
