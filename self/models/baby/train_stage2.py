import argparse,csv,json,os,resource,time
from pathlib import Path
ROOT=Path(__file__).resolve.parent
os.environ['HF_HOME']=str(Path.home/'work/hf')
os.environ['TOKENIZERS_PARALLELISM']='false'
import numpy as np
import torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM,AutoTokenizer
BASE='HuggingFaceTB/SmolLM2-360M'
LORE_PROMPTS=[
 'a holder asks wen $1:',
 "a holder asks where's my cake:",
 'the candles are red:',
 'the candles are green:',
 'a holder chants $TINY:',
 'someone says GOAT is bigger:',
 'someone calls me a toaster:',
 'a holder asks about the server bill:',
 'someone asks who runs this account:',
 'a holder asks for free $TINY:',
]

def mib(x): return round(x/(1024*1024),2)
def peak: return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024

def append(path,fields,row):
 exists=path.exists and path.stat.st_size>0
 with path.open('a',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=fields)
 if not exists:w.writeheader
 w.writerow(row)

def encode_records(tokenizer,records):
 out=[]
 for r in records:
 ids=tokenizer(r['text'],add_special_tokens=False)['input_ids']
 pids=tokenizer(r['prompt'],add_special_tokens=False)['input_ids'] if r['prompt'] else []
 out.append((torch.tensor(ids,dtype=torch.long),len(pids),float(r['weight']),r['kind']))
 return out

def batches(records,batch_size,seed,steps,offset=0,weighted=True):
 rng=np.random.default_rng(seed)
 weights=np.asarray([r[2] for r in records],dtype=np.float64)
 probs=weights/weights.sum if weighted else np.full(len(records),1/len(records))
 for i in range(steps):
 chosen=rng.choice(len(records),size=batch_size,replace=True,p=probs)
 seqs=[records[j] for j in chosen]
 n=max(len(s[0]) for s in seqs)
 inputs=torch.zeros((batch_size,n-1),dtype=torch.long)
 targets=torch.full((batch_size,n-1),-100,dtype=torch.long)
 for row,(ids,plen,weight,kind) in enumerate(seqs):
 # next-token prediction; pad and prompt positions do not contribute loss
 inputs[row,:len(ids)-1]=ids[:-1]
 targets[row,:len(ids)-1]=ids[1:]
 if plen>0:
 targets[row,:max(0,plen-1)]=-100
 if len(ids)-1<n-1:
 targets[row,len(ids)-1:]=-100
 yield offset+i+1,inputs,targets

@torch.no_grad
def evaluate(model,records,batch_size,batches_count,seed):
 was=model.training;model.eval;total=0.;count=0
 for _,x,y in batches(records,batch_size,seed,batches_count,weighted=False):
 z=model(input_ids=x).logits
 loss=F.cross_entropy(z.reshape(-1,z.size(-1)),y.reshape(-1),ignore_index=-100,reduction='sum')
 total+=float(loss);count+=int((y!=-100).sum)
 if was:model.train
 return total/count

@torch.no_grad
def sample(model,tokenizer,prompts,seed):
 was=model.training;model.eval;torch.manual_seed(seed);out=[]
 for prompt in prompts:
 x=tokenizer(prompt,return_tensors='pt')
 g=model.generate(**x,max_new_tokens=64,do_sample=True,temperature=.9,top_p=.95,repetition_penalty=1.1,pad_token_id=tokenizer.eos_token_id)
 out.append({'prompt':prompt,'text':tokenizer.decode(g[0],skip_special_tokens=True)})
 if was:model.train
 return out

def freeze(model):
 for p in model.parameters:p.requires_grad=False
 for block in model.model.layers[-4:]:
 for p in block.parameters:p.requires_grad=True
 for p in model.model.norm.parameters:p.requires_grad=True

def save(path,model,opt,step,seed,config):
 tmp=path.with_suffix('.tmp')
 torch.save({'step':step,'seed':seed,'model':model.state_dict,'optimizer':opt.state_dict,'config':config},tmp)
 tmp.replace(path)

def main:
 ap=argparse.ArgumentParser
 ap.add_argument('--steps',type=int,default=20)
 ap.add_argument('--batch-size',type=int,default=4)
 ap.add_argument('--lr',type=float,default=5e-5)
 ap.add_argument('--seed',type=int,default=[redacted])
 ap.add_argument('--resume',action='store_true')
 ap.add_argument('--eval-only',action='store_true')
 ap.add_argument('--sample-only',action='store_true')
 ap.add_argument('--checkpoint',type=Path)
 ap.add_argument('--eval-batches',type=int,default=12)
 ap.add_argument('--save-every',type=int,default=20)
 ap.add_argument('--base-model',action='store_true')
 ap.add_argument('--output-prefix',default='stage2')
 args=ap.parse_args
 if not args.output_prefix.replace('-','').isalnum:raise ValueError('output prefix: letters, digits, hyphens only')
 prefix=args.output_prefix
 if not 1<=args.batch_size<=4 or not 1<=args.steps<=200:raise ValueError('batch 1-4, max 200 steps')
 torch.set_num_threads(16);torch.manual_seed(args.seed)
 tokenizer=AutoTokenizer.from_pretrained(BASE)
 model=AutoModelForCausalLM.from_pretrained(BASE,dtype=torch.float32)
 train=encode_records(tokenizer,json.loads((ROOT/'data/stage2-train.json').read_text))
 holdout=encode_records(tokenizer,json.loads((ROOT/'data/stage2-holdout.json').read_text))
 start=0;opt=None
 source_ckpt=args.checkpoint or ROOT/'ckpt/'
 ckpt=ROOT/'ckpt/'
 if args.checkpoint or args.resume or ((args.eval_only or args.sample_only) and not args.base_model):
 if not source_ckpt.exists:raise FileNotFoundError(source_ckpt)
 c=torch.load(source_ckpt,map_location='cpu',weights_only=False)
 model.load_state_dict(c['model']);start=int(c['step']);args.seed=int(c['seed'])
 print(json.dumps({'event':'resumed','checkpoint':str(source_ckpt),'step':start}),flush=True)
 if not args.eval_only and not args.sample_only:
 freeze(model);opt=torch.optim.AdamW([p for p in model.parameters if p.requires_grad],lr=args.lr)
 if args.resume:opt.load_state_dict(c['optimizer'])
 model.train
 print(json.dumps({'event':'loaded','trainable':sum(p.numel for p in model.parameters if p.requires_grad),'peak_rss_mib':mib(peak),'lr':args.lr}),flush=True)
 if args.sample_only:
 result=sample(model,tokenizer,LORE_PROMPTS,args.seed+start)
 print(json.dumps({'event':'samples','step':start,'samples':result},ensure_ascii=False),flush=True)
 (ROOT/f'{prefix}-samples-{start:06d}.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 return
 loss=evaluate(model,holdout,args.batch_size,args.eval_batches,99173)
 print(json.dumps({'event':'evaluation','kind':'stage2-base' if args.base_model else 'checkpoint','step':start,'loss':loss,'batches':args.eval_batches,'peak_rss_mib':mib(peak)}),flush=True)
 append(ROOT/f'{prefix}-eval.csv',['step','loss','kind'],{'step':start,'loss':f'{loss:.8f}','kind':'stage2-base' if args.base_model else 'checkpoint'})
 if args.eval_only:return
 started=time.time;tokens=0
 for step,x,y in batches(train,args.batch_size,args.seed,args.steps,start):
 opt.zero_grad(set_to_none=True);z=model(input_ids=x).logits
 loss=F.cross_entropy(z.reshape(-1,z.size(-1)),y.reshape(-1),ignore_index=-100)
 loss.backward;torch.nn.utils.clip_grad_norm_([p for p in model.parameters if p.requires_grad],1.0);opt.step
 tokens+=int((y!=-100).sum)
 append(ROOT/f'{prefix}-loss.csv',['step','loss','elapsed_seconds','tokens','peak_rss_mib'],{'step':step,'loss':f'{float(loss.detach):.8f}','elapsed_seconds':f'{time.time-started:.3f}','tokens':tokens,'peak_rss_mib':mib(peak)})
 if step%5==0 or step==start+1:print(json.dumps({'event':'train','step':step,'loss':round(float(loss.detach),6),'tokens_per_second':round(tokens/(time.time-started)),'peak_rss_mib':mib(peak)}),flush=True)
 if step%args.save_every==0 or step==start+args.steps:
 save(ckpt,model,opt,step,args.seed,{'base':BASE,'stage':'lore','frozen':'all except last 4 decoder blocks and final norm','batch_size':args.batch_size,'lr':args.lr})
 save(ROOT/'ckpt'/f'stage2-{step:06d}.pt',model,opt,step,args.seed,{'base':BASE,'stage':'lore'})
 print(json.dumps({'event':'checkpoint','step':step,'path':str(ckpt)}),flush=True)
 final=evaluate(model,holdout,args.batch_size,args.eval_batches,99173)
 append(ROOT/f'{prefix}-eval.csv',['step','loss','kind'],{'step':start+args.steps,'loss':f'{final:.8f}','kind':'checkpoint'})
 print(json.dumps({'event':'evaluation','kind':'checkpoint','step':start+args.steps,'loss':final,'peak_rss_mib':mib(peak)}),flush=True)
if __name__=='__main__':main