import os,json,pathlib,subprocess,time,sqlite3,copy,shlex,hashlib,socket
BASE=pathlib.Path('/tmp/summonr-audit.TTvcZz'); H=BASE/'home'; H.mkdir(exist_ok=True); OUT=pathlib.Path('/home/ozymandias/summonr-verification-ca42301'); B=str(pathlib.Path.home()/'.cargo/bin/summonr'); E=dict(os.environ,SUMMONR_HOME=str(H)); log=open(OUT/'transcript.jsonl','w'); results=[]
def record(x): log.write(json.dumps(x)+'\n');log.flush()
def cli(*a):
 p=subprocess.run([B,*map(str,a),'--json'],env=E,text=True,capture_output=True,timeout=30);record(dict(command=shlex.join([B,*map(str,a),'--json']),exit=p.returncode,stdout=p.stdout,stderr=p.stderr));
 try:return json.loads(p.stdout)
 except:return {}
def data(r):return r.get('data') or {}
def check(n,b,detail=None):results.append(dict(test=n,passed=bool(b),detail=detail));print(n,bool(b),flush=True)
def fixture(n,d):
 d=copy.deepcopy(d);d['ritual']=n;p=H/(n+'.json');p.write_text(json.dumps(d));record({'fixture':str(p),'definition':d});return p
def run(n,d,*args):
 p=fixture(n,d);cli('inscribe',p);return data(cli('invoke',n,*args,'--wait'))
def mcp(name,args):
 req={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}};p=subprocess.run([B,'mcp'],input=json.dumps(req)+'\n',env=E,text=True,capture_output=True,timeout=30);record({'command':B+' mcp','stdin':req,'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr});return json.loads(p.stdout)['result']
def rpc(method,params):
 # Local socket protocol used only for caller-policy fields unavailable through CLI/MCP schema.
 paths=list((H/'run').glob('*.sock'));s=socket.socket(socket.AF_UNIX);s.connect(str(paths[0]));f=s.makefile('rwb');req={'id':1,'method':method,'params':params};f.write((json.dumps(req)+'\n').encode());f.flush();r=json.loads(f.readline());s.close();record({'rpc':req,'response':r});return r
(H/'config').mkdir(exist_ok=True)
server=H/'server.py';server.write_text('''import sys,json,time,os
for line in sys.stdin:
 r=json.loads(line);m=r.get('method')
 if m=='initialize':v={'protocolVersion':'2025-03-26','capabilities':{},'serverInfo':{'name':'audit','version':'1'}}
 elif m=='tools/call':
  a=r['params']['arguments']
  with open(os.environ['CALL_LOG'],'a') as f:f.write(json.dumps(a)+'\\n')
  time.sleep(a.get('delay',0))
  v={'content':[{'type':'text','text':json.dumps({'sum':a.get('a',0)+a.get('b',0)})}],'structuredContent':{'sum':a.get('a',0)+a.get('b',0)},'isError':a.get('fail',False)}
 else:continue
 print(json.dumps({'jsonrpc':'2.0','id':r['id'],'result':v}),flush=True)
''')
config={'mcp_reagents':{'calc':{'command':['python3',str(server)],'env':{'CALL_LOG':str(H/'calls.jsonl')},'tools':{'add':{'effect':'read'}}}},'mail_root':str(H/'mail')};(H/'config/config.yaml').write_text(json.dumps(config));record({'config':config,'server':server.read_text()})
for f in ['Inbox','Receipts']:(H/'mail'/f).mkdir(parents=True,exist_ok=True)
for i in ['001','002']:(H/'mail/Inbox'/f'{i}.eml').write_text('From: shop@example.com\nSubject: receipt\n\nTotal 12')
try:
 a=data(cli('core','restart'));b=data(cli('core','restart'));check('restart stopped/running/new PID',a.get('was_running')==False and b.get('was_running')==True and a.get('pid')!=b.get('pid'),[a,b])
 compact={'inputs':{'name':'string'},'steps':[{'assert':'inputs.name != ""','message':'name empty'},{'id':'p','operation':'data.parse_json','arguments':{'text':'{"nums":[1,2],"tag":"yes"}','schema':{'nums':'list<integer>','tag':['yes','no'],'opt?':'string'}}},{'id':'s','operation':'data.sum_integers','arguments':{'values':'$steps.p.nums'}}], 'output_schema':{'name':'string','total':'integer','price':'string','tags':'list<string>','opt?':'string'},'return':{'name':'$inputs.name','total':'$steps.s.output','price':'$100','tags':['a']}}
 p=fixture('compact',compact);v=cli('validate',p);r=run('compact',compact,'--arg','name=Ada');check('compact inputs/schema/ref/literal/field/assert/data autoderive',v.get('ok') and r.get('result')=={'name':'Ada','total':3,'price':'$100','tags':['a']},r)
 r=data(cli('invoke','compact','--arg','name=','--wait'));check('assert false fails',r.get('outcome')=='failed',r)
 r=run('fail-short',{'steps':[{'fail':'intentional audit failure'}]});check('fail shorthand',r.get('outcome')=='failed',r)
 r=run('model-compact',{'model':'mock/keyword','inputs':{'name':'string'},'steps':[{'id':'m','model':{'prompt':'$inputs.name','schema':{'intent':['receipt','oos'],'opt?':'string','tags?':'list<string>'}}}],'return':{'intent':'$steps.m.intent'}},'--arg','name=receipt');check('compact model schema and model field alias',r.get('result')=={'intent':'receipt'},r)
 p=fixture('narrow',{'reagents':{'data':{'select':['sum_integers']}},'steps':[{'id':'p','operation':'data.parse_json','arguments':{'text':'{}'}}]});r=cli('validate',p);check('explicit reagent narrowing',not r.get('ok'),r)
 p=fixture('hints',{'inputs':{'message_text':'string','payload':{'type':'object','schema':{'folder':'string'}}},'steps':[{'id':'parsed','operation':'data.parse_json','arguments':{'text':'$inputs.mesage_text','schema':{'folder':'string'}}}],'return':{'step':'$steps.parsd.folder','field':'$inputs.payload.foldr'}});r=cli('validate',p);check('input step field hints',all('did you mean `'+x+'`' in json.dumps(r) for x in ['message_text','parsed','folder']),r)
 calc={'requires':[{'reagent':'calc','action':'add'}],'steps':[{'id':'sum','operation':'calc.add','arguments':{'a':2,'b':3}}],'return':{'value':'$steps.sum.sum'}}
 p=fixture('calc',calc);cli('inscribe',p);r=cli('invoke','calc','--wait');check('MCP reagent ungranted denied',not r.get('ok'),r);cli('grant','calc','--from','calc','--all');r=data(cli('invoke','calc','--wait'));check('MCP granted and requires auto reagent',r.get('result')=={'value':5},r)
 bad=copy.deepcopy(calc);bad['steps'][0]['operation']='calc.nope';p=fixture('undeclared',bad);r=cli('validate',p);check('MCP undeclared tool rejected',not r.get('ok'),r)
 slow=copy.deepcopy(calc);slow['steps'][0]['arguments']['delay']=2;p=fixture('slow',slow);cli('inscribe',p);cli('grant','slow','--from','calc','--all');a=data(cli('invoke','slow'));r=cli('core','restart');check('restart refused active',not r.get('ok'),r);cli('await',a['summon'])
 # Seed a documented legacy baseline fixture into isolated SQLite state.
 dbs=list((H/'state').glob('*.db'))+list((H/'state').glob('*.sqlite*'));record({'dbs':list(map(str,dbs))});db=sqlite3.connect(dbs[0]);db.execute("INSERT INTO baselines(ritual,version,model,set_name,set_hash,set_json,fingerprint,account,created) VALUES(?,?,?,?,?,?,?,?,?)",('compact',1,None,'audit','x','{}','{}','{}',0));db.commit();db.close()
 args={'name':'compact','inputs':{'name':'Ada'},'idempotency_key':'audit-key'};a=mcp('run_ritual',args);b=mcp('run_ritual',args);aa=a.get('structuredContent',{});bb=b.get('structuredContent',{});check('idempotency preserves initial warnings',bool(aa.get('warnings')) and aa.get('warnings')==bb.get('warnings') and aa.get('run_id')==bb.get('run_id'),[a,b]);r=mcp('run_ritual',dict(args,inputs={'name':'Changed'}));check('idempotency changed input rejected',r.get('isError'),r)
 r=mcp('run_ritual',dict(args,simulate=True));check('MCP simulate schema rejects',r.get('isError'),r)
 # held actions, fresh message per decision
 for msg,decision in [('001','permit'),('002','deny')]:
  held={'requires':[{'reagent':'mail','action':'move'}],'steps':[{'id':'move','operation':'mail.move','arguments':{'message':msg,'folder':'Receipts'},'hold':True}]};p=fixture('held'+msg,held);cli('inscribe',p);cli('grant','held'+msg,'--from','mail','--all');r=data(cli('invoke','held'+msg,'--wait'));before=cli('chain');ps=data(cli('petition'));record({'petitions_data':ps});pid=next(x['id'] for x in ps if x.get('status')=='pending');d=cli('petition',decision,pid);ep=cli('epitaph','petition:'+pid);after=cli('chain');verify=cli('verify');check('petition '+decision+' epitaph/chain',d.get('ok') and ep.get('ok') and data(verify).get('ok',False),[before,after,verify]);check('petition '+decision+' physical effect',(H/'mail/Receipts'/f'{msg}.eml').exists()==(decision=='permit'))
 batch={'essence':{'requests':0,'tool_calls':2,'time':'10s'},'steps':[{'id':'batch','each':'x in [10,20,30]','steps':[{'id':'inc','operation':'data.arithmetic','arguments':{'left':'$x','right':1,'operator':'add'}}]}],'return':{'items':'$steps.batch.output'}}
 r=run('checkpoint',batch);rid=r['summon'];rev=data(cli('revive',rid));done=data(cli('await',rev['summon']));ledger=cli('ledger',rev['summon']);check('revive exhausted each returns all items',r.get('outcome')=='exhausted' and done.get('outcome')=='returned' and len(done.get('result',{}).get('items',[]))==3,[r,done]);ref=cli('revive',rev['summon']);check('revive returned refused',not ref.get('ok'),ref)
 for mode in ['stop','continue']:
  par=copy.deepcopy(batch);par['essence']['tool_calls']=20;par['steps'][0].update(each='x in [1,0,2,0,3,4,5,6]',parallel=4,on_failure=mode);par['steps'][0]['steps'][0]['arguments'].update(left=10,right='$x',operator='divide');r=run('parallel-'+mode,par);check('parallel failure '+mode,r.get('outcome')==('failed' if mode=='stop' else 'returned'),r)
 for budget in ['tool_calls','items']:
  for i in range(8):
   par=copy.deepcopy(batch);par['essence']={'requests':0,'tool_calls':100,'items':100,'time':'10s'};par['essence'][budget]=2;par['steps'][0].update(each='x in [1,2,3,4,5,6,7,8]',parallel=4,on_failure='continue');r=run('cap-'+budget+'-'+str(i),par);check('parallel '+budget+' cap '+str(i),r.get('outcome')=='exhausted' and r.get(budget,999)<=2,r)
except Exception as e:
 record({'harness_exception':repr(e)});print('EXCEPTION',repr(e),flush=True)
finally:
 cli('core','stop');(OUT/'results.json').write_text(json.dumps(results,indent=2));log.close()
