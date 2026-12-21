import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {getHeapStatistics} from 'node:v8';
const roots=[process.env.PDF_NODE_MODULES,path.join(path.dirname(fileURLToPath(import.meta.url)),'node_modules'),path.join(process.cwd(),'node_modules'),path.join(path.dirname(process.execPath),'..','node_modules')].filter(Boolean);
let require;
for(const root of roots){try{const r=createRequire(path.join(root,'..','package.json'));r.resolve('pdfjs-dist');require=r;break;}catch{}}
if(!require)throw new Error('Install pdfjs-dist and @napi-rs/canvas, or set PDF_NODE_MODULES.');
const {createCanvas,DOMMatrix,ImageData,Path2D}=require('@napi-rs/canvas');
Object.assign(globalThis,{DOMMatrix,ImageData,Path2D});
const pdfjs=await import(pathToFileURL(require.resolve('pdfjs-dist/legacy/build/pdf.mjs')));
const packageRoot=path.dirname(require.resolve('pdfjs-dist/package.json'));
const documentOptions={
  disableFontFace:true,stopAtErrors:true,verbosity:0,cMapPacked:true,
  cMapUrl:path.join(packageRoot,'cmaps')+'/',
  standardFontDataUrl:path.join(packageRoot,'standard_fonts')+'/',
  wasmUrl:path.join(packageRoot,'wasm')+'/',
  iccUrl:path.join(packageRoot,'iccs')+'/'
};
const [file,pageNumber,mode='render',widthArg='1404',png]=process.argv.slice(2);
const number=Number(pageNumber),width=Number(widthArg);
if(mode!=='compare-worker'&&(!Number.isInteger(number)||number<1||!Number.isInteger(width)||width<1))throw new Error('Invalid benchmark page/width.');
const compareSnapshots=(a,b,page,allow)=>{
  if(a.width!==b.width||a.height!==b.height)throw new Error('PDF.js dimensions changed.');
  const before=Buffer.from(a.data.buffer,a.data.byteOffset,a.data.byteLength);
  const after=Buffer.from(b.data.buffer,b.data.byteOffset,b.data.byteLength);
  if(before.equals(after))return {page,width:a.width,height:a.height,ok:true,exact:true,peak:0,mean:0,outsideEdgeBand:0};
  let peak=0,sum=0,outside=0;const ink=new Uint8Array(a.width*a.height);
  for(let i=0;i<ink.length;i++)ink[i]=Math.round(.299*a.data[i*4]+.587*a.data[i*4+1]+.114*a.data[i*4+2])<250?1:0;
  for(let i=0;i<ink.length;i++){
    let changed=false;
    for(let c=0;c<3;c++){const delta=Math.abs(a.data[i*4+c]-b.data[i*4+c]);peak=Math.max(peak,delta);sum+=delta;changed ||= delta>0;}
    if(changed&&allow){const x=i%a.width,y=Math.floor(i/a.width);let lo=1,hi=0;
      for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++){const j=Math.min(a.height-1,Math.max(0,y+dy))*a.width+Math.min(a.width-1,Math.max(0,x+dx));lo=Math.min(lo,ink[j]);hi=Math.max(hi,ink[j]);}
      if(lo===hi)outside++;
    }
  }
  const mean=sum/(ink.length*3),ok=peak===0||(allow&&peak<=96&&mean<=1.5&&outside===0);
  return {page,width:a.width,height:a.height,ok,exact:peak===0,peak,mean,outsideEdgeBand:outside};
};
if(mode==='preflight'){
  const files=[require.resolve('pdfjs-dist/legacy/build/pdf.mjs'),require.resolve('@napi-rs/canvas'),
    ...Object.keys(require.cache).filter(file=>file.endsWith('.node'))].sort();
  const modules=files.map(file=>({file,sha256:createHash('sha256').update(fs.readFileSync(file)).digest('hex')}));
  console.log(JSON.stringify({version:pdfjs.version,dependencies:'ready',modules}));
}
else if(mode==='compare-worker'){
  const candidate=pageNumber,workerWidth=Number(widthArg),allow=png==='edges';
  if(!Number.isInteger(workerWidth)||workerWidth<1)throw new Error('Invalid verification width.');
  const flags=process.argv.slice(6);
  const batchedGc=flags.includes('batched-gc');
  let pageCache=flags.includes('page-cache');
  const heapThreshold=batchedGc||pageCache?getHeapStatistics().heap_size_limit/2:0;
  let pagesSinceGc=0;
  let pagesSinceCleanup=0;
  const tasks=[file,candidate].map(name=>{
    const bytes=fs.readFileSync(name);
    // PDF.js can take ownership of a full Uint8Array backing buffer.
    const data=batchedGc&&bytes.byteOffset===0&&bytes.byteLength===bytes.buffer.byteLength?
      new Uint8Array(bytes.buffer):new Uint8Array(bytes);
    return pdfjs.getDocument({...documentOptions,data});
  });
  const [sourceDocument,candidateDocument]=await Promise.all(tasks.map(task=>task.promise));
  // RSS includes native canvas and image memory that V8 heap statistics miss.
  const cacheRssLimit=pageCache?process.memoryUsage.rss()+256*1024**2:0;
  async function snapshot(document,page){
    const p=await document.getPage(page),initial=p.getViewport({scale:1}),v=p.getViewport({scale:workerWidth/initial.width});
    const canvas=createCanvas(Math.ceil(v.width),Math.ceil(v.height));
    await p.render({canvasContext:canvas.getContext('2d'),viewport:v,annotationMode:pdfjs.AnnotationMode.ENABLE}).promise;
    const pixels=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
    if(pageCache&&!p.cleanup())throw new Error(`PDF.js page ${page} cleanup did not finish.`);
    return {width:canvas.width,height:canvas.height,data:pixels};
  }
  process.stdin.setEncoding('utf8');let pending='';
  for await(const chunk of process.stdin){pending+=chunk;let split;
    while((split=pending.indexOf('\n'))>=0){const line=pending.slice(0,split).trim();pending=pending.slice(split+1);if(!line)continue;
      const page=Number(line);
      let compareFailed=false;
      try{const a=await snapshot(sourceDocument,page);const b=await snapshot(candidateDocument,page);console.log(JSON.stringify(compareSnapshots(a,b,page,allow)));}
      catch(error){compareFailed=true;console.log(JSON.stringify({page,error:String(error?.message||error)}));}
      const memory=pageCache?process.memoryUsage():null;
      const cachePressure=memory!==null&&(memory.rss>=cacheRssLimit||memory.heapUsed>=heapThreshold);
      if(cachePressure){
        pageCache=false;
        console.error(`PDF.js page cache disabled after memory pressure on page ${page}.`);
      }
      pagesSinceCleanup++;
      if(!pageCache||pagesSinceCleanup>=4||compareFailed){
        await Promise.all([sourceDocument.cleanup(),candidateDocument.cleanup()]);
        pagesSinceCleanup=0;
      }
      pagesSinceGc++;
      if(!batchedGc||pagesSinceGc>=4||cachePressure||process.memoryUsage().heapUsed>=heapThreshold){
        globalThis.gc?.();pagesSinceGc=0;
      }
    }
  }
  await Promise.all(tasks.map(task=>task.destroy()));
}
else if(mode==='compare'){
  async function snapshot(name){
    const task=pdfjs.getDocument({...documentOptions,data:new Uint8Array(fs.readFileSync(name))}),d=await task.promise;
    const p=await d.getPage(number),initial=p.getViewport({scale:1}),v=p.getViewport({scale:width/initial.width});
    const canvas=createCanvas(Math.ceil(v.width),Math.ceil(v.height));
    await p.render({canvasContext:canvas.getContext('2d'),viewport:v,annotationMode:pdfjs.AnnotationMode.ENABLE}).promise;
    const result={width:canvas.width,height:canvas.height,data:canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data};
    await task.destroy();return result;
  }
  const a=await snapshot(file);globalThis.gc?.();const b=await snapshot(png);
  const result=compareSnapshots(a,b,number,process.argv[7]==='edges');console.log(JSON.stringify(result));
  process.exitCode=result.ok?0:1;
}else{
const measure=async fn=>{const t=performance.now(),cpu=process.cpuUsage();const result=await fn();const c=process.cpuUsage(cpu);return {result,wall:(performance.now()-t)/1000,cpu:(c.user+c.system)/1e6,rss:process.memoryUsage().rss};};
const start=performance.now(),startCPU=process.cpuUsage();
const task=pdfjs.getDocument({...documentOptions,data:new Uint8Array(fs.readFileSync(file))});
const loaded=await measure(()=>task.promise);
const doc=loaded.result,page=await doc.getPage(number),view=page.getViewport({scale:1});
const viewport=page.getViewport({scale:width/view.width});
const output={version:pdfjs.version,file,page:number,mode,width,height:Math.ceil(viewport.height),load:{wall:loaded.wall,cpu:loaded.cpu},rss:loaded.rss};
if(mode==='prepare'){
  const annotations=await measure(()=>page.getAnnotations({intent:'display'}));
  const prepared=await measure(()=>page.getOperatorList({intent:'display',annotationMode:pdfjs.AnnotationMode.ENABLE}));
  output.annotations={wall:annotations.wall,cpu:annotations.cpu,count:annotations.result.length};
  output.prepare={wall:prepared.wall,cpu:prepared.cpu};output.operators=prepared.result.fnArray.length;
  output.rss=Math.max(output.rss,annotations.rss,prepared.rss);
}else{
  let canvas;
  const draw=()=>{canvas=createCanvas(Math.ceil(viewport.width),Math.ceil(viewport.height));return page.render({canvasContext:canvas.getContext('2d'),viewport,annotationMode:pdfjs.AnnotationMode.ENABLE}).promise;};
  const cold=await measure(draw);
  const c=process.cpuUsage(startCPU);
  output.cold={wall:cold.wall,cpu:cold.cpu};output.ready={wall:(performance.now()-start)/1000,cpu:(c.user+c.system)/1e6};
  const cached=await measure(draw);output.cached={wall:cached.wall,cpu:cached.cpu};output.rss=Math.max(output.rss,cold.rss,cached.rss);
  output.pixelHash=createHash('sha256').update(canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data).digest('hex');
  if(png)fs.writeFileSync(png,canvas.toBuffer('image/png'));
}
console.log(JSON.stringify(output));await task.destroy();
}
