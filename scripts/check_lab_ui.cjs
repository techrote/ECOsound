#!/usr/bin/env node
/* Optional browser qualification. Playwright is a development dependency only.
 * The runner starts its own server so browser and server share a network namespace.
 * Real archive data and local DSP/evolution endpoints are exercised; no API mocks.
 */
"use strict";
const fs = require("node:fs/promises");
const path = require("node:path");
const crypto = require("node:crypto");
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const playwright = require(process.env.ECOSOUND_PLAYWRIGHT_MODULE || "playwright");
const args = {};
for(let i=2;i<process.argv.length;i++){const key=process.argv[i].replace(/^--/, "");args[key]=process.argv[i+1]&&!process.argv[i+1].startsWith("--")?process.argv[++i]:true;}
const root=path.resolve(__dirname,".."), output=path.resolve(args.output||"/tmp/ecosound-browser-qa");
const archive=path.resolve(args.archive||path.join(root,"archive"));
const workspace=path.resolve(args.workspace||"/tmp/ecosound-browser-workspace");
const port=Number(args.port||8876), url=args.url||`http://127.0.0.1:${port}`;
const mutable=Boolean(args.mutable), empty=Boolean(args.empty);
const result={schema:"ecosound.browser-qualification.v1",run_utc:new Date().toISOString(),
  browser:args.browser||"firefox",mode:empty?"empty-to-populated":mutable?"mutable":"static",
  checks:[],errors:[],frontend_sha256:{},served_frontend_sha256:{}};
const hash=bytes=>crypto.createHash("sha256").update(bytes).digest("hex");
const check=(name,detail={})=>{result.checks.push({name,passed:true,...detail});console.log(`PASS ${name}`);};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let browser,server,log="";

async function ready(){
  for(let i=0;i<100;i++){
    try{const response=await fetch(url);if(response.ok)return;}catch(_){}
    if(server&&server.exitCode!==null)throw new Error(`Server exited: ${log}`);
    await pause(100);
  }
  throw new Error(`Server did not become ready: ${log}`);
}
async function main(){
  await fs.mkdir(output,{recursive:true});
  result.test_script_sha256=hash(await fs.readFile(__filename));
  for(const name of ["index.html","style.css","app.js"])
    result.frontend_sha256[name]=hash(await fs.readFile(path.join(root,"ecosound/web",name)));
  try{result.archive_index_sha256=hash(await fs.readFile(path.join(archive,"index.json")));}catch(_){}
  if(!args.url){
    const command=args["static-dir"]?["-m","http.server",String(port),"--bind","127.0.0.1","--directory",path.resolve(args["static-dir"])]:
      ["-m","ecosound","serve","--archive",archive,"--workspace",workspace,"--port",String(port),"--no-browser"];
    server=spawn(process.env.PYTHON||"python",command,{cwd:root,stdio:["ignore","pipe","pipe"]});
    server.stdout.on("data",data=>log+=data);server.stderr.on("data",data=>log+=data);
  }
  await ready();
  for(const name of ["index.html","style.css","app.js"]){
    const response=await fetch(`${url}/${name==="index.html"?"":name}`);
    assert(response.ok,`Cannot fetch ${name}`);
    result.served_frontend_sha256[name]=hash(Buffer.from(await response.arrayBuffer()));
    assert.equal(result.served_frontend_sha256[name],result.frontend_sha256[name],`Served ${name} differs from repository`);
  }
  check("served_frontend_matches_repository");
  const launch={headless:true};if(args.executable)launch.executablePath=args.executable;
  if(result.browser==="chromium")launch.args=["--no-sandbox"];
  browser=await playwright[result.browser].launch(launch);result.browser_version=browser.version();
  const page=await browser.newPage({viewport:{width:1440,height:1100},reducedMotion:"reduce"});
  page.on("pageerror",error=>result.errors.push(error.message));
  await page.goto(url,{waitUntil:"networkidle"});
  const count=()=>page.locator(".instrument-card").count();
  const noOverflow=()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1);
  const playDecode=async()=>{await page.locator("#play").click();await page.waitForFunction(()=>{const a=document.getElementById("audio");return a.currentTime>.05&&a.duration>0;});const duration=await page.locator("#audio").evaluate(a=>a.duration);await page.locator("#audio").evaluate(a=>a.pause());return duration;};
  const startCampaign=async(evaluations,seed)=>{
    await page.locator("#campaign-evaluations").fill(String(evaluations));
    await page.locator("#campaign-seed").fill(String(seed));
    const response=page.waitForResponse(r=>r.url().endsWith("/api/campaign")&&r.request().method()==="POST");
    await page.locator("#campaign-form").evaluate(form=>form.requestSubmit());
    const data=await (await response).json();assert(data.job_id,JSON.stringify(data));return data.job_id;
  };
  const waitComplete=()=>page.waitForFunction(()=>document.getElementById("campaign-status").textContent==="Campaign complete",{},{timeout:180000});
  if(empty){
    assert.equal(await count(),0);check("empty_archive_has_no_invented_cards");
    assert(await page.locator("#map-empty").isVisible());check("empty_map_explains_next_action");
    assert(!(await page.locator("#campaign-start").isDisabled()));check("empty_archive_can_start_search");
    await startCampaign(64,1234);await waitComplete();
    assert(await count()>0);check("real_campaign_populates_empty_archive",{retained:await count()});
    assert(await page.locator("#selection-body").isVisible());check("new_organism_selected");
    check("new_organism_wav_decodes",{duration:await playDecode()});
    await page.screenshot({path:path.join(output,"empty-to-populated.png"),fullPage:true});
    assert.equal(result.errors.length,0);check("no_browser_javascript_exceptions");return;
  }
  await page.waitForSelector(".instrument-card");const initialCount=await count();
  assert(initialCount>=2);check("real_archive_populated",{count:initialCount});
  assert(await noOverflow());check("desktop_layout_no_horizontal_overflow");
  assert.equal(await page.locator("#mutate-button").isDisabled(),!mutable);
  assert.equal(await page.locator("#campaign-start").isDisabled(),!mutable);check("engine_actions_match_connection_mode");
  await page.screenshot({path:path.join(output,"desktop.png"),fullPage:true});
  await page.screenshot({path:path.join(output,"desktop-viewport.png")});
  await page.locator("#tab-phenotype").click();assert(await page.locator(".metric-item").count()>=10);check("measured_metrics_and_phenotype_inspection");
  await page.locator("#inspector").screenshot({path:path.join(output,"phenotype.png")});
  await page.locator("#tab-lineage").click();await page.waitForSelector("#lineage details");
  assert(await page.locator(".lineage-item").count()>=2);check("full_ancestry_lazy_loaded_with_genomes");
  await page.locator("#tab-genome").click();assert((await page.locator("#genome-code").textContent()).includes("ecosound.genome.v1"));check("genome_json_inspection");
  await page.locator(".provenance-details summary").click();
  assert((await page.locator("#provenance-code").textContent()).includes("sha256"));check("render_provenance_available");
  check("preview_wav_decodes",{duration:await playDecode()});
  await page.locator("#phrase-mode").check();const phraseDuration=await playDecode();assert(phraseDuration>5);check("multi_note_phrase_wav_decodes",{duration:phraseDuration});await page.locator("#phrase-mode").uncheck();
  await page.locator("#search").fill("no-such-organism-zzzz");assert.equal(await count(),0);assert(await page.locator("#empty-results").isVisible());
  await page.locator("#search").fill("");assert.equal(await count(),initialCount);check("search_and_honest_empty_filter");
  await page.locator("#favourite").click();await page.locator("#favourites-filter").click();assert.equal(await count(),1);await page.locator("#favourites-filter").click();check("favourite_and_saved_filter");
  const beforeName=await page.locator("#selected-name").textContent();await page.locator("#landscape").focus();await page.keyboard.press("ArrowRight");assert.notEqual(await page.locator("#selected-name").textContent(),beforeName);check("keyboard_map_navigation");
  await page.locator("#axis-x").selectOption("noise");await page.locator("#axis-y").selectOption("impulsiveness");assert.equal(await page.locator("#map-x-label").textContent(),"NOISE");assert.equal(await page.locator("#map-y-label").textContent(),"IMPULSIVENESS");check("descriptor_axes_switch");
  if(mutable){
    await page.locator(".render-settings summary").click();await page.locator("#render-pitch").fill("330");await page.locator("#render-duration").fill("1.2");
    await page.locator("#render-form").evaluate(form=>form.requestSubmit());await page.waitForFunction(()=>document.getElementById("play-label").textContent.includes("Custom render"),{},{timeout:60000});
    const customDuration=await playDecode();assert(customDuration>=1&&customDuration<1.5);check("custom_pitch_duration_render_and_playback",{duration:customDuration});
    const beforeMutation=await count();await page.locator("#mutate-button").click();await page.waitForFunction(()=>!document.getElementById("mutate-button").disabled,{},{timeout:120000});
    assert(!(await page.locator("#toast").getAttribute("class")||"").includes("error"));const children=await count()-beforeMutation;assert(children>0);check("real_mutation_retains_measured_children",{children});
    assert(await page.locator("#family-tray").isVisible());assert(await page.locator(".family-card").count()>=2);check("parent_offspring_comparison_visible");
    await page.locator(".family-card").nth(1).click();await page.waitForFunction(()=>document.getElementById("audio").currentTime>.05);await page.locator("#audio").evaluate(a=>a.pause());check("comparison_child_preview_decodes");
    const beforeBreed=await count();await page.locator("#breed-button").click();await page.locator("#breed-confirm").click();await page.waitForFunction(()=>!document.getElementById("breed-dialog").open,{},{timeout:120000});
    assert(!(await page.locator("#toast").getAttribute("class")||"").includes("error"));assert(await count()>beforeBreed);check("real_breeding_retains_measured_offspring",{children:await count()-beforeBreed});
    const beforeCampaign=await count();await startCampaign(64,1234);await waitComplete();assert.equal(await page.locator("#campaign-progress-bar").evaluate(e=>e.value),100);check("bounded_campaign_completes_and_exports",{retained:await count()-beforeCampaign});
    await page.screenshot({path:path.join(output,"interactive-complete.png"),fullPage:true});
    const stoppedId=await startCampaign(2000,9876);await page.waitForSelector("#live-map-caption:visible",{timeout:120000});assert((await page.locator("#map-count").textContent()).includes("live niches"));check("live_campaign_niches_visible");
    await page.locator(".landscape-panel").screenshot({path:path.join(output,"live-campaign.png")});
    const stopResponse=page.waitForResponse(r=>r.url().endsWith(`/api/campaign/${stoppedId}/stop`));await page.locator("#campaign-stop").click();assert((await stopResponse).ok());
    await page.waitForFunction(()=>document.getElementById("campaign-status").textContent==="Campaign stopped",{},{timeout:120000});assert((await page.locator("#campaign-result").textContent()).includes("Checkpoint preserved"));check("stop_control_preserves_checkpoint_status");
    if(server){const checkpoint=await fs.readFile(path.join(workspace,"campaigns",stoppedId,"checkpoint.json"));assert(checkpoint.length>100);check("stopped_campaign_checkpoint_exists_on_disk",{sha256:hash(checkpoint),bytes:checkpoint.length});}
  }
  await page.setViewportSize({width:390,height:844});await page.reload({waitUntil:"networkidle"});await page.waitForSelector(".instrument-card");assert(await noOverflow());check("mobile_layout_no_horizontal_overflow");
  assert.equal(await page.locator("#favourites-count").textContent(),"1");check("favourites_persist_across_reload");
  await page.screenshot({path:path.join(output,"mobile.png"),fullPage:true});
  await page.setViewportSize({width:768,height:1024});assert(await noOverflow());check("tablet_layout_no_horizontal_overflow");
  assert.equal(result.errors.length,0);check("no_browser_javascript_exceptions");
}
main().then(()=>{result.passed=true;}).catch(error=>{result.passed=false;result.failure=error.stack;console.error(error);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();
  if(server&&server.exitCode===null){const exited=new Promise(resolve=>server.once("exit",resolve));server.kill();await Promise.race([exited,pause(3000)]);}
  await fs.mkdir(output,{recursive:true});await fs.writeFile(path.join(output,"report.json"),JSON.stringify(result,null,2)+"\n");await fs.writeFile(path.join(output,"server.log"),log);
  console.log(`${result.passed?"PASS":"FAIL"}: ${result.checks.length} checks; report ${path.join(output,"report.json")}`);
});
