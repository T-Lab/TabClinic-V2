"use strict";
const $ = id => document.getElementById(id);
const PAGE_SIZE = 100;
const state = {dataset:null, patch:null, capabilities:null, catalog:[], offset:0, cells:[], total:0, detail:null, tree:null, graphScope:"field", graphExpanded:[], activeCase:null, busy:false, loadingMore:false, poll:null, request:0};
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = n => Number(n || 0).toLocaleString();
const percent = n => n == null ? "—" : `${(n*100).toFixed(1)}%`;
const patch = () => state.dataset?.patches.find(p => p.id === state.patch);
const query = extra => new URLSearchParams({dataset:state.dataset.id, patch:state.patch, ...extra});
const field = s => String(s).replace(/([a-z])([A-Z])/g,"$1 $2");
function patchLabel(p) { return p.name; }
function ensembleLabel(origin) {return origin==='existing' ? 'Existing checks' : origin==='added' ? 'Added checks' : origin;}
function treeLabel(tree) {return `${ensembleLabel(tree.forest)} · ${tree.name}`;}

async function api(path, payload) {
  const response = await fetch(`/api/workspace/${path}`, payload === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "Request failed");
  return value;
}
function notice(message, error=false) { $("notice").hidden = !message; $("notice").textContent = message; $("notice").className = error ? "error" : ""; }
async function action(task) {
  if (state.busy) return;
  state.busy = true; document.body.setAttribute("aria-busy","true");
  try { notice(""); await task(); } catch (error) { notice(error.message,true); }
  finally { state.busy=false; document.body.setAttribute("aria-busy","false"); }
}
function chooseVote(detail) {
  const votes=detail.cell.votes;
  return votes.find(v => v.prediction===detail.cell.prediction && v.toolEvidence?.status==="likely_typo") || votes.find(v => v.prediction===detail.cell.prediction) || votes[0];
}
async function selectCell(row,column) {
  state.detail=await api(`cell?${query({row,column})}`);
  state.graphScope="field";state.graphExpanded=[];
  state.tree=chooseVote(state.detail)?.tree;
  document.querySelectorAll("[data-cell]").forEach(tr => {const c=state.cells[Number(tr.dataset.cell)];tr.classList.toggle("selected",c.row===row && c.column===column);});
  renderEvidence();
  $("evidence").scrollTop=0;
}
async function loadHistory() {
  const data=await api("datasets");
  $("datasetHistory").innerHTML='<option value="">Choose a dataset…</option>'+data.datasets.map(d=>`<option value="${d.id}">${esc(d.name)}</option>`).join("");
  $("datasetHistory").value=state.dataset?.id || "";
  $("datasetHistory").hidden=!data.datasets.length;
}
async function loadDataset(id,patchId) {
  ++state.request;
  clearTimeout(state.poll);
  const data=await api(`state?${new URLSearchParams({dataset:id})}`);
  state.dataset=data; state.patch=patchId || (data.patches.some(p=>p.id===state.patch) ? state.patch : data.patches[0].id);
  state.detail=null; state.activeCase=null;state.offset=0;
  $("filter").value="1"; $("columnFilter").value="";

  history.replaceState(null,"",`?dataset=${encodeURIComponent(id)}`);
  await loadHistory();renderDataset();
  await loadCells();
  if (data.patches.some(p=>["queued","running"].includes(p.status))) state.poll=setTimeout(pollJob,1500);
}
async function pollJob() {
  try {
    const wasRunning=["queued","running"].includes(patch().status);
    state.dataset=await api(`state?${new URLSearchParams({dataset:state.dataset.id})}`);
    renderDataset();
    if (wasRunning && !["queued","running"].includes(patch().status)) await loadCells();
    if (state.dataset.patches.some(p=>["queued","running"].includes(p.status))) state.poll=setTimeout(pollJob,1500);
  } catch(error) {notice(error.message,true);}
}
const card=(label,value,detail,accent="")=>`<div class="card ${accent}"><div><span>${esc(label)}</span><strong>${esc(value)}</strong></div><p>${esc(detail)}</p></div>`;
function emptyWorkspace(resetURL=true) {
  ++state.request;clearTimeout(state.poll);
  Object.assign(state,{dataset:null,patch:null,detail:null,tree:null,cells:[],total:0,offset:0,activeCase:null,graphExpanded:[],graphScope:"field"});

  if(resetURL)history.replaceState(null,"",location.pathname);
  $("workspace").hidden=false;$("datasetName").textContent="Quality Assessment Overview";
  $("datasetMeta").textContent="";$("export").hidden=true;$("browseErrors").disabled=true;
  $("reportCards").innerHTML=card("Rows assessed","—","")+card("Detected errors","—","","accent")+card("Detection F1","—","");
  $("casebook").hidden=true;$("casebook").innerHTML="";
  $("evidence").innerHTML='<div class="workspace-empty"><span class="empty-data-icon" aria-hidden="true">＋</span><h3>Check your data</h3><p>Add data to find errors and inspect the checks behind each result.</p></div>';
  $("batchList").innerHTML='<p class="no-batches small muted">No data added</p>';$("batchCount").textContent="";
  $("selectBatch").hidden=false;$("restartReplay").hidden=true;$("addBatch").hidden=true;
  for(const id of ["runPanel","incrementalPanel"]){$(id).hidden=true;$(id).innerHTML="";}
  $("mergedSummary").innerHTML="";$("cells").innerHTML="";$("datasetHistory").value="";
  if($("browseDialog").open)$("browseDialog").close();
}
function renderDataset() {
  const d=state.dataset,p=patch(),s=d.summary;
  $("workspace").hidden=false;$("export").hidden=false;$("browseErrors").disabled=false;
  $("datasetName").textContent="Quality Assessment Overview";
  $("datasetMeta").hidden=false;
  $("datasetMeta").textContent=d.name;
  $("export").href=`/api/workspace/export?${new URLSearchParams({dataset:d.id})}`;
  $("selectBatch").hidden=true;
  $("restartReplay").hidden=false;
  $("addBatch").hidden=false;
  $("reportCards").innerHTML=card("Rows assessed",fmt(s.rows),`${d.columns.length} columns`)+card("Detected errors",fmt(s.flagged),`${percent(s.flaggedRate)} of cells`,"accent")+card("Detection F1",percent(s.metrics?.f1),s.metrics ? `Precision ${percent(s.metrics.precision)} · Recall ${percent(s.metrics.recall)}` : "Add a reference to evaluate accuracy");
  $("batchList").innerHTML=d.patches.map(b=>`<button role="tab" aria-selected="${b.id===p.id}" class="batch ${b.id===p.id ? "active" : ""}" data-patch="${b.id}"><b>${esc(patchLabel(b))}</b><span>${b.summary ? `${fmt(b.summary.flagged)} ${b.summary.flagged===1 ? "error" : "errors"}` : `${fmt(b.rows)} rows`}</span>${!b.merged ? '<small>Preview</small>' : ""}</button>`).join("");
  $("batchCount").textContent=`${fmt(p.rows)} rows · ${d.columns.length} columns`;
  document.querySelectorAll("[data-patch]").forEach(button=>button.onclick=()=>action(async()=>{
    state.patch=button.dataset.patch;state.detail=null;state.activeCase=null;state.offset=0;$("filter").value="1";$("columnFilter").value="";renderDataset();
    await loadCells();
  }));
  $("batchTitle").textContent=patchLabel(p);
  const selected=$("columnFilter").value;
  $("columnFilter").innerHTML='<option value="">All fields</option>'+d.columns.map(c=>`<option value="${esc(c)}">${esc(field(c))}</option>`).join("");
  $("columnFilter").value=d.columns.includes(selected) ? selected : "";
  renderRun();renderIncremental();renderPipeline();renderCases();renderEvidence();
}
function renderPipeline(){
  const d=state.dataset,s=d.summary,m=s.metrics;
  $("mergedSummary").innerHTML=`<div class="section-label">Quality report</div><p class="report-scope">${fmt(s.rows)} rows · ${d.patches.filter(b=>b.merged).length} ${d.patches.filter(b=>b.merged).length===1 ? "source" : "sources"}</p><div class="pipeline-metrics"><div><span>Total errors</span><b>${fmt(s.flagged)}</b></div><div><span>Precision</span><b>${percent(m?.precision)}</b></div><div><span>Recall</span><b>${percent(m?.recall)}</b></div><div><span>F1 score</span><b>${percent(m?.f1)}</b></div></div>`;
}
function renderRun() {
  const p=patch(),s=p.summary;
  $("runPanel").hidden=!!s && p.merged;
  if($("runPanel").hidden){$("runPanel").innerHTML="";return;}
  let html="";
  if(["queued","running"].includes(p.status)) html=`<div class="assessment-loading" role="status"><span class="loading-spinner" aria-hidden="true"></span><span>${esc(p.stage || 'Checking data…')}</span></div>`;
  else {
    if(p.status==="failed")html+=`<p class="error-text">${esc(p.error)}</p>`;
    if(s)html+=`<p>${fmt(s.flagged)} ${s.flagged===1 ? 'error' : 'errors'} detected.</p><button id="mergeBatch" class="primary">Update report</button>`;
    else html+=`<p>Check ${esc(p.name)} with your configured model.</p><button id="runAnalysis" class="primary">Run assessment</button>`;
  }
  $("runPanel").innerHTML=html;
  $("mergeBatch")?.addEventListener("click",()=>action(async()=>{await api("merge",{dataset:state.dataset.id,patch:p.id});await loadDataset(state.dataset.id,p.id);}));
  $("runAnalysis")?.addEventListener("click",()=>action(async()=>{
    if(!state.capabilities.settings.configured){openSettings();return;}
    await api("analyze",{dataset:state.dataset.id,patch:p.id});await loadDataset(state.dataset.id,p.id);
  }));
}
function renderIncremental() {
  const inc=patch().incremental;
  $('incrementalPanel').hidden=!inc;
  if(!inc){$('incrementalPanel').innerHTML='';return;}
  const scores=inc.scores;
  $('incrementalPanel').innerHTML=`<div class="section-label">Detection Contributions</div><div class="pipeline-gain"><div><b>+${inc.newOnly}</b><span>Found only by added checks</span></div><div><b>+${inc.oldOnly}</b><span>Found only by existing checks</span></div></div><details class="comparison-details"><summary>Compare detection results</summary><table class="incremental-table"><thead><tr><th>Checks</th><th>Errors</th><th>F1</th></tr></thead><tbody>${[['old_only','Existing checks'],['new_only','Added checks'],['incremental_union','Combined']].map(([k,label])=>`<tr><td>${label}</td><td>${fmt(scores[k].errors)}</td><td>${percent(scores[k].metrics?.f1)}</td></tr>`).join('')}</tbody></table></details>`;
}
const caseName=c=>c.title || "Example";
async function openCase(c) {
  ++state.request;
  state.activeCase=c.id;
  $("filter").value=c.prediction ? "1" : c.truth ? "fn" : "0";
  $("columnFilter").value=c.column;
  const found=await api(`cells?${query({offset:0,limit:100,flagged:$("filter").value,column:c.column})}`);
  const index=found.cells.findIndex(v=>v.row===c.row && v.column===c.column);
  state.offset=index<0 ? 0 : Math.floor(index/PAGE_SIZE)*PAGE_SIZE;
  state.detail=null;renderCases();await loadCells(false);await selectCell(c.row,c.column);
}
function renderCases() {
  const cases=patch().cases || [];
  $("casebook").hidden=!cases.length;
  $("casebook").innerHTML=`<span class="small muted">Explore errors</span><div class="case-chips">${cases.map(c=>`<button class="${state.activeCase===c.id ? "active" : ""}" data-case="${esc(c.id)}">${esc(caseName(c))}</button>`).join("")}</div>`;
  document.querySelectorAll("[data-case]").forEach(b=>b.onclick=()=>action(()=>openCase(cases.find(c=>c.id===b.dataset.case))));
}
async function loadCells(autoSelect=true) {
  const request=++state.request;
  const result=await api(`cells?${query({offset:state.offset,limit:PAGE_SIZE,flagged:$("filter").value,column:$("columnFilter").value})}`);
  if(request!==state.request)return;
  state.cells=result.cells;state.total=result.total;
  renderCellRows();
  $("issueScroll").scrollTop=0;
  if(autoSelect && result.cells.length && !state.detail) await selectCell(result.cells[0].row,result.cells[0].column);
  else if(!result.cells.length && autoSelect){state.detail=null;renderEvidence();}
}
function renderCellRows() {
  $("cells").innerHTML=state.cells.length ? state.cells.map((c,i)=>`<tr data-cell="${i}" tabindex="0" role="button" aria-label="Inspect row ${c.row+1}, ${esc(c.column)}"><td class="row-number">${c.row+1}</td><td class="cell-field">${esc(field(c.column))}</td><td><code title="${esc(c.value || "(empty)")}">${esc(c.value || "(empty)")}</code></td><td><span class="tag ${c.prediction ? "flagged" : "complete"}">${c.prediction ? "Error" : "No error"}</span></td></tr>`).join("") : '<tr><td colspan="4"><div class="empty">No cells match this view.</div></td></tr>';
  document.querySelectorAll("[data-cell]").forEach(tr=>{
    const cell=state.cells[Number(tr.dataset.cell)];
    tr.classList.toggle("selected",state.detail?.cell.row===cell.row && state.detail?.cell.column===cell.column);
    const inspect=()=>action(async()=>{const c=state.cells[Number(tr.dataset.cell)];await selectCell(c.row,c.column);if($("browseDialog").open)$("browseDialog").close();});
    tr.onclick=inspect;tr.onkeydown=e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();inspect();}};
  });
  $("resultCount").textContent=`${fmt(state.total)} cells`;
  $("pageLabel").textContent=`${fmt(state.cells.length)} of ${fmt(state.total)}`;
  $("listFooter").hidden=state.cells.length>=state.total;
  $("loadMore").disabled=state.loadingMore;
}
async function appendCells() {
  if(state.loadingMore || state.busy || state.cells.length>=state.total)return;
  state.loadingMore=true;$("loadMore").disabled=true;
  const request=state.request;
  try{
    const result=await api(`cells?${query({offset:state.cells.length,limit:PAGE_SIZE,flagged:$("filter").value,column:$("columnFilter").value})}`);
    if(request!==state.request)return;
    state.cells.push(...result.cells);state.total=result.total;renderCellRows();
  }catch(error){notice(error.message,true);}finally{state.loadingMore=false;$("loadMore").disabled=false;}
}
function ruleName(n) {return n.params?.label || n.name || n.node_id;}
function nodeFunction(n) {
  if(n.kind==='leaf')return n.leaf_value ? 'Error' : 'No error';
  return n.params?.display_function || (n.kind==='gnn' ? 'relational_check()' : (n.name || 'rule_fn')+'()');
}
function projectedTree(tree,column,scope) {
  const all=new Map(tree.nodes.map(n=>[n.node_id,n]));
  const resolve=id=>{
    const seen=new Set();
    while(all.has(id)){
      if(seen.has(id))return null;
      seen.add(id);const n=all.get(id),applies=n.params?.applies_to;
      if(scope!=="field" || n.kind!=="rule" || !Array.isArray(applies) || applies.includes(column))return id;
      id=n.false_child;
    }
    return null;
  };
  const root=resolve(tree.nodes[0]?.node_id),nodes=[],edges=[],seen=new Set();
  function visit(id){
    if(!id || seen.has(id))return;
    seen.add(id);const n=all.get(id);nodes.push(n);
    if(n.kind!=="leaf")for(const [branch,child] of [[false,n.false_child],[true,n.true_child]]){
      const to=resolve(child);if(to){edges.push({from:id,to,branch});visit(to);}
    }
  }
  visit(root);
  return {root,nodes,edges};
}
function treeGraph(tree,vote,column) {
  if(!tree?.nodes?.length)return '<div class="graph-fallback">No decision tree is available for this assessment.</div>';
  const model=projectedTree(tree,column,state.graphScope),lookup=new Map(model.nodes.map(n=>[n.node_id,n]));
  const sourceChildren=id=>model.edges.filter(e=>e.from===id).sort((a,b)=>Number(b.branch)-Number(a.branch));
  const visible=new Set(),collapsed=new Set(),displayEdges=[];
  function visit(id){
    if(!id || visible.has(id))return;
    visible.add(id);const n=lookup.get(id);if(!n || n.kind==='leaf')return;
    if(state.graphScope==='field' && !state.graphExpanded.includes(id)){collapsed.add(id);return;}
    for(const e of sourceChildren(id)){displayEdges.push(e);visit(e.to);}
  }
  visit(model.root);
  const positions=new Map(),widths=new Map(),nodeWidths=new Map();let maxDepth=0;
  const textMeasure=document.createElement('canvas').getContext('2d');
  textMeasure.font=`600 16px ${getComputedStyle(document.body).fontFamily}`;
  for(const n of model.nodes)nodeWidths.set(n.node_id,Math.max(n.kind==='leaf' ? 80 : 128,Math.ceil(textMeasure.measureText(nodeFunction(n)).width)+30));
  const childEdges=id=>displayEdges.filter(e=>e.from===id);
  function measure(id){
    const children=childEdges(id),nodeWidth=nodeWidths.get(id);
    const width=Math.max(nodeWidth,children.reduce((sum,e)=>sum+measure(e.to),0)+Math.max(0,children.length-1)*24);
    widths.set(id,width);return width;
  }
  function layout(id,left,depth){
    const children=childEdges(id),subtreeWidth=widths.get(id);
    const childrenWidth=children.reduce((sum,e)=>sum+widths.get(e.to),0)+Math.max(0,children.length-1)*24;
    let start=left+(subtreeWidth-childrenWidth)/2;
    const coords=children.map(e=>{const p=layout(e.to,start,depth+1);start+=widths.get(e.to)+24;return p;});
    const x=coords.length ? coords.reduce((sum,p)=>sum+p.x,0)/coords.length : left+subtreeWidth/2;
    const p={x,y:28+depth*90,w:nodeWidths.get(id)};positions.set(id,p);maxDepth=Math.max(maxDepth,depth);return p;
  }
  const width=model.root ? Math.max(300,measure(model.root)+28) : 300;
  if(model.root)layout(model.root,(width-widths.get(model.root))/2,0);
  const height=64+maxDepth*90;
  const path=vote.path.filter(id=>visible.has(id)),pairs=new Set(path.slice(1).map((id,i)=>path[i]+'|'+id));
  const events=new Map((vote.evidence || []).map(e=>[e.node_id,e]));
  const edges=displayEdges.map(e=>{
    const a=positions.get(e.from),b=positions.get(e.to),mid=(a.y+b.y)/2;
    const active=pairs.has(e.from+'|'+e.to) && (events.get(e.from)?.branch===undefined || events.get(e.from).branch===e.branch);
    return `<g class="tree-edge ${active ? 'active' : ''}" data-edge-from="${esc(e.from)}" data-edge-to="${esc(e.to)}"><path d="M ${a.x} ${a.y+20} C ${a.x} ${mid} ${b.x} ${mid} ${b.x} ${b.y-20}" marker-end="url(#tree-arrow-${active ? 'active' : 'idle'})"/><text x="${(a.x+b.x)/2+(e.branch ? -7 : 7)}" y="${mid-3}" text-anchor="middle">${e.branch ? 'T' : 'F'}</text></g>`;
  });
  const nodes=[...visible].map(id=>{
    const n=lookup.get(id),p=positions.get(id),visited=path.includes(id),isCollapsed=collapsed.has(id);
    const toggle=n.kind!=='leaf' && state.graphScope==='field' ? `<g class="tree-toggle" data-toggle-node="${esc(id)}" role="button" tabindex="0" aria-label="${isCollapsed ? 'Expand' : 'Collapse'} ${esc(nodeFunction(n))}" aria-expanded="${!isCollapsed}"><circle class="expand-badge" cx="${p.x+p.w/2-1}" cy="${p.y-15}" r="11"/><text class="expand-symbol" x="${p.x+p.w/2-1}" y="${p.y-11}" text-anchor="middle">${isCollapsed ? '+' : '−'}</text></g>` : '';
    return `<g class="tree-node ${visited ? 'visited' : ''} ${n.kind==='leaf' ? 'leaf '+(n.leaf_value ? 'error-leaf' : 'no-error-leaf') : ''} ${isCollapsed ? 'collapsed' : ''}" data-tree-node="${esc(id)}" data-node-name="${esc(n.name || '')}" data-collapsed="${isCollapsed}" role="group" aria-label="${esc(nodeFunction(n))}"><title>${esc(ruleName(n))}${visited ? ' · selected path' : ''}</title><g class="node-body" data-inspect-node="${esc(id)}" role="button" tabindex="0" aria-label="Inspect ${esc(nodeFunction(n))}"><rect x="${p.x-p.w/2}" y="${p.y-20}" width="${p.w}" height="40" rx="5"/><text x="${p.x}" y="${p.y+5.5}" text-anchor="middle">${esc(nodeFunction(n))}</text></g>${toggle}</g>`;
  }).join('');
  return `<div class="tree-canvas" aria-label="Decision tree visualization"><svg class="tree-svg" viewBox="0 0 ${width} ${height}" style="min-width:${state.graphScope==='all' || visible.size>15 ? width : Math.min(width,520)}px;height:${height}px" role="img" aria-label="${esc(treeLabel(tree))} decision tree"><defs><marker id="tree-arrow-idle" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="#a5b8d5"/></marker><marker id="tree-arrow-active" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="#e69b27"/></marker></defs>${edges.filter(s=>!s.includes('tree-edge active')).join('')}${edges.filter(s=>s.includes('tree-edge active')).join('')}${nodes}</svg></div><div class="tree-legend"><span><i></i> Selected path</span><span>T / F = true / false</span></div><div id="nodeInspector" class="node-inspector" hidden></div>`;
}
function inspectTreeNode(tree,vote,id) {
  const node=tree.nodes.find(n=>n.node_id===id),box=$("nodeInspector");
  if(!node || !box)return;
  document.querySelectorAll("[data-tree-node]").forEach(g=>g.classList.toggle("selected",g.dataset.treeNode===id));
  const event=vote.evidence?.find(e=>e.node_id===id),visited=vote.path.includes(id);
  const result=node.kind==="leaf" ? (node.leaf_value ? "Error" : "No error") : visited ? (event?.applicable===false ? "Not applicable" : event?.branch===undefined ? "Visited" : `Returned ${event.branch ? "true" : "false"}`) : "Not reached";
  box.hidden=false;
  box.innerHTML=`<div class="node-inspector-head"><code>${esc(nodeFunction(node))}</code><span>${esc(result)}</span><button id="closeNode" class="quiet" aria-label="Close node details">×</button></div>${node.name==="local_typo_tool" ? '<p>Returns Error when the typo tool returns <code>likely_typo</code>.</p>' : ""}${node.code ? `<details><summary>Python function</summary><pre>${esc(node.code)}</pre></details>` : ""}`;
  $("closeNode").onclick=()=>{box.hidden=true;document.querySelectorAll("[data-tree-node]").forEach(g=>g.classList.remove("selected"));};
}
function typoEvidence(result) {
  if(!result)return "";
  const matches=result.matches.filter(m=>result.status!=="likely_typo" || m.status==="likely_typo");
  if(!matches.length)return "";
  return `<div class="typo-evidence"><span class="eyebrow">${result.status==="likely_typo" ? "POSSIBLE TYPO" : "SPELLING CANDIDATES"}</span>${matches.map(m=>`<div class="spelling-pair"><del>${esc(m.token)}</del><span>→</span><strong>${m.candidates.map(c=>esc(c.candidate)).join(" / ")}</strong></div><p>${m.candidates[0].support_rows!=null ? `Supported by ${m.candidates[0].support_rows} sample records.` : "Checked against the yes/no field values."}</p>`).join("")}</div>`;
}
function renderEvidence() {
  const d=state.detail;
  if(!d){$('evidence').innerHTML='<div class="empty"><h3>Select a cell</h3><p>Browse errors, or select a cell from your data.</p></div>';return;}
  const c=d.cell,vote=c.votes.find(v=>v.tree===state.tree) || c.votes[0],tree=d.trees.find(t=>t.id===vote?.tree);
  const nodes=Object.fromEntries((tree?.nodes || []).map(n=>[n.node_id,n]));
  const recorded=Object.fromEntries((vote?.evidence || []).map(e=>[e.node_id,e]));
  const steps=(vote?.path || []).map((id,i)=>{
    const n=nodes[id] || recorded[id] || {node_id:id,name:id,kind:'rule'},e=recorded[id],next=vote.path[i+1];
    return {n,e,branch:e?.branch ?? (next ? n.true_child===next : null)};
  }).filter(s=>s.e?.applicable!==false);
  const errorNode=steps.filter(s=>s.n.kind!=='leaf').at(-1);
  const why=vote.prediction ? `${errorNode ? ruleName(errorNode.n) : 'Detection rule'} routes this cell to an Error leaf.` : 'This tree returns No error.';
  const context=`<details class="secondary-details"><summary>Row context</summary><div class="context-scroll"><table class="context-table"><thead><tr><th>Field</th><th>Input</th>${d.referenceContext ? '<th>Reference</th>' : ''}</tr></thead><tbody>${Object.entries(d.context).map(([k,v])=>`<tr class="${d.referenceContext && d.referenceContext[k]!==v ? 'reference-difference' : ''}"><td>${esc(field(k))}</td><td>${esc(v)}</td>${d.referenceContext ? `<td>${esc(d.referenceContext[k])}</td>` : ''}</tr>`).join('')}</tbody></table></div></details>`;
  const pathList=`<details class="inspector-path"><summary>Decision path</summary><ol>${steps.map(s=>`<li><span class="branch-badge">${s.n.kind==='leaf' ? '↳' : s.branch ? 'T' : 'F'}</span><span>${esc(s.n.kind==='leaf' ? (vote.prediction ? 'Error' : 'No error') : nodeFunction(s.n))}</span></li>`).join('')}</ol></details>`;
  $('evidence').innerHTML=`<div class="explorer-layout"><section class="visual-tree"><div class="tree-choice"><label class="sr-only" for="treeSelect">Tree</label><select id="treeSelect">${d.trees.map(t=>`<option data-tree="${esc(t.id)}" value="${esc(t.id)}" ${t.id===vote.tree ? 'selected' : ''}>${esc(treeLabel(t))} · ${c.votes.find(v=>v.tree===t.id)?.prediction ? 'Error' : 'No error'}</option>`).join('')}</select><select id="treeScope" aria-label="Tree view"><option value="field" ${state.graphScope==='field' ? 'selected' : ''}>Selected field</option><option value="all" ${state.graphScope==='all' ? 'selected' : ''}>Full tree</option></select></div><details class="decision-details" open><summary>Decision tree</summary>${treeGraph(tree,vote,c.column)}</details></section><aside class="cell-inspector"><h3>Cell Inspector</h3><div class="cell-selectors"><label>Row<input id="inspectRow" type="number" min="1" max="${patch().rows}" value="${c.row+1}"></label><label>Column<select id="inspectColumn">${state.dataset.columns.map(col=>`<option value="${esc(col)}" ${col===c.column ? 'selected' : ''}>${esc(field(col))}</option>`).join('')}</select></label></div><div class="cell-value">${esc(c.value || '(empty)')}</div><button id="inspectCell" class="primary">Inspect cell</button>${typoEvidence(vote.toolEvidence)}${vote.toolEvidence?.status==='likely_typo' ? '' : `<p class="reason">${esc(why)}</p>`}<div class="cell-result"><span class="section-label">Overall result</span><span class="tag ${c.prediction ? 'error-status' : 'complete'}">${c.prediction ? 'Error' : 'No error'}</span>${c.forestResults?.length===2 ? `<div class="forest-results">${c.forestResults.map(g=>`<span class="${g.prediction ? 'detected' : ''}">${esc(ensembleLabel(g.forest))} · ${g.prediction ? 'Error' : 'No error'}</span>`).join('')}</div>` : ''}</div>${pathList}${context}<details class="review-box"><summary>${d.review && d.review.decision!=='pending' ? `Reviewed · ${esc(d.review.decision)}` : 'Review this error'}</summary><textarea id="reviewNote" rows="2" placeholder="Note (optional)">${esc(d.review?.note || '')}</textarea><div class="actions"><button data-decision="confirmed" class="primary">Confirm</button><button data-decision="dismissed">Dismiss</button><button data-decision="pending" class="quiet">Reset</button></div></details></aside></div>`;
  $('treeSelect').onchange=()=>{state.tree=$('treeSelect').value;state.graphExpanded=[];renderEvidence();};
  $('treeScope').onchange=()=>{state.graphScope=$('treeScope').value;state.graphExpanded=[];renderEvidence();};
  $('inspectCell').onclick=()=>action(async()=>{
    const row=Number($('inspectRow').value)-1,col=$('inspectColumn').value;
    if(!Number.isInteger(row) || row<0 || row>=patch().rows)throw new Error(`Choose a row from 1 to ${patch().rows}.`);
    state.activeCase=null;renderCases();await selectCell(row,col);
  });
  document.querySelectorAll('[data-inspect-node]').forEach(g=>{
    const inspect=()=>inspectTreeNode(tree,vote,g.dataset.inspectNode);
    g.onclick=inspect;g.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();inspect();}};
  });
  document.querySelectorAll('[data-toggle-node]').forEach(g=>{
    const toggle=()=>{
      const id=g.dataset.toggleNode;
      if(state.graphExpanded.includes(id)){
        const descendants=new Set(),lookup=new Map(tree.nodes.map(n=>[n.node_id,n]));
        function collect(key){if(!key || descendants.has(key))return;descendants.add(key);const n=lookup.get(key);if(n?.kind!=='leaf'){collect(n?.true_child);collect(n?.false_child);}}
        collect(id);state.graphExpanded=state.graphExpanded.filter(key=>!descendants.has(key));
      }else state.graphExpanded.push(id);
      renderEvidence();document.querySelectorAll('[data-toggle-node]').forEach(el=>{if(el.dataset.toggleNode===id)el.focus({preventScroll:true});});
    };
    g.onclick=toggle;g.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();toggle();}};
  });
  document.querySelectorAll('[data-decision]').forEach(b=>b.onclick=()=>action(async()=>{
    const result=await api('review',{dataset:state.dataset.id,patch:state.patch,row:c.row,column:c.column,run:d.run,decision:b.dataset.decision,note:$('reviewNote').value});
    state.detail.review=result;state.dataset=await api(`state?${new URLSearchParams({dataset:state.dataset.id})}`);
    renderDataset();await loadCells(false);
  }));
}
let importingBatch=false;
function openUpload(isBatch){importingBatch=isBatch;$("uploadForm").reset();$("uploadTitle").textContent=isBatch ? "Add data" : "Upload CSV";$("datasetNameField").hidden=isBatch;$("uploadDialog").showModal();}
$("newDataset").onclick=()=>openUpload(false);$("addBatch").onclick=()=>openUpload(true);$("closeUpload").onclick=()=>$("uploadDialog").close();
$("datasetHistory").onchange=()=>{const id=$("datasetHistory").value;if(id){$("datasetHistory").closest(".app-menu").open=false;action(()=>loadDataset(id));}};
$("uploadForm").onsubmit=e=>{e.preventDefault();action(async()=>{
  const dirty=$("dirtyFile").files[0],clean=$("cleanFile").files[0];if(!dirty)throw new Error("Choose a CSV file.");
  const result=await api("import",{dataset:importingBatch ? state.dataset.id : undefined,name:$("inputName").value,batchName:$("inputBatch").value,filename:dirty.name,dirtyContent:await dirty.text(),cleanContent:clean ? await clean.text() : ""});
  $("uploadDialog").close();await loadDataset(result.dataset,result.patch);
});};
$("selectData").onclick=$("selectBatch").onclick=()=>openUpload(!!state.dataset);
const startOver=()=>action(async()=>{emptyWorkspace();await loadHistory();});
$("openDemo").onclick=()=>{$("openDemo").closest("details").open=false;startOver();};
$("restartReplay").onclick=startOver;
for(const id of ["filter","columnFilter"])$(id).onchange=()=>action(async()=>{state.offset=0;state.detail=null;state.activeCase=null;renderCases();await loadCells();});
$("loadMore").onclick=appendCells;
$("browseErrors").onclick=()=>$("browseDialog").showModal();
$("closeBrowse").onclick=()=>$("browseDialog").close();
$("issueScroll").onscroll=()=>{const el=$("issueScroll");if(el.scrollHeight-el.scrollTop-el.clientHeight<100)appendCells();};
async function init(){state.busy=true;document.body.setAttribute("aria-busy","true");try{
  const params=new URLSearchParams(location.search);
  const explicit=params.get("dataset");emptyWorkspace(!explicit);
  state.capabilities=await api("capabilities");await loadHistory();
  if(explicit)await loadDataset(explicit);
}catch(error){notice(error.message,true);}finally{state.busy=false;document.body.setAttribute("aria-busy","false");}}
function openSettings(){
  const config=state.capabilities.settings;
  $('provider').value=config.provider || 'openai';
  $('baseUrl').value=config.baseUrl || 'https://api.openai.com/v1';
  $('modelId').value=config.model || '';
  $('apiKey').value='';
  $('apiKey').placeholder=config.configured ? 'Saved for this session; leave blank to keep' : 'Enter your API key';
  $('keyStatus').textContent=config.configured ? 'API key configured for this session.' : 'Your key stays in memory until the application closes.';
  $('nodeMode').value=config.nodeMode || 'rules';
  $('nodeMode').querySelector('[value="hybrid"]').disabled=!state.capabilities.hybridReady;
  $('samplePercent').value=config.samplePercent || 10;
  $('treeCount').value=config.treeCount || 5;
  $('settingsError').hidden=true;
  $('settingsDialog').showModal();
}
$('modelSettings').onclick=openSettings;
$('closeSettings').onclick=()=>{$('apiKey').value='';$('settingsDialog').close();};
$('settingsDialog').addEventListener('cancel',()=>{$('apiKey').value='';});
$('provider').onchange=()=>{
  $('baseUrl').value={openai:'https://api.openai.com/v1',deepseek:'https://api.deepseek.com',custom:''}[$('provider').value];
  $('apiKey').value='';$('modelId').value='';
};
$('settingsForm').onsubmit=async e=>{
  e.preventDefault();const button=$('settingsForm').querySelector('[type="submit"]');button.disabled=true;
  try{
    state.capabilities=await api('settings',{provider:$('provider').value,baseUrl:$('baseUrl').value,model:$('modelId').value,apiKey:$('apiKey').value,
      nodeMode:$('nodeMode').value,samplePercent:Number($('samplePercent').value),treeCount:Number($('treeCount').value)});
    $('apiKey').value='';$('settingsDialog').close();notice('Model settings saved.');
  }catch(error){$('settingsError').textContent=error.message;$('settingsError').hidden=false;}
  finally{button.disabled=false;}
};
$('forgetKey').onclick=async()=>{try{state.capabilities=await api('settings',{forget:true});$('apiKey').value='';$('settingsDialog').close();notice('API key cleared.');}catch(error){$('settingsError').textContent=error.message;$('settingsError').hidden=false;}};
init();
