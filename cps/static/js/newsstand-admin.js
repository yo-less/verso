/* Filter and edit magazine metadata without losing pending changes or reloading. */
(function(){
  "use strict";
  var root = document.getElementById("newsstand-editor");
  if (!root) return;
  var fields = ["publication","issue","year","month","label"];
  var rows = Array.from(root.querySelectorAll("[data-issue-id]"));
  var original = new Map(), dirty = new Set(), busy = false;
  var publication = document.getElementById("newsstand-publication");
  var year = document.getElementById("newsstand-year");
  var source = document.getElementById("newsstand-source");
  var search = document.getElementById("newsstand-search");
  var count = document.getElementById("newsstand-count");
  var status = document.getElementById("newsstand-save-status");
  var saveAll = document.getElementById("newsstand-save-all");
  function read(row) {
    var value = {source:row.dataset.source};
    fields.forEach(function(field){
      var input = row.querySelector('[name="'+field+'"]');
      value[field] = field === "year" || field === "month" ? (input.value === "" ? null : Number(input.value)) : input.value.trim();
    });
    return value;
  }
  function fill(select, values, start) {
    var selected = select.value;
    while(select.options.length > start) select.remove(start);
    values.forEach(function(value){
      var option = document.createElement("option");
      option.value = String(value); option.textContent = String(value); select.appendChild(option);
    });
    if(Array.from(select.options).some(function(o){return o.value===selected;})) select.value=selected;
  }
  function options() {
    var values = Array.from(original.values());
    fill(publication,Array.from(new Set(values.map(function(v){return v.publication;}))).sort(function(a,b){return a.localeCompare(b);}),1);
    fill(year,Array.from(new Set(values.map(function(v){return v.year;}).filter(Boolean))).sort(function(a,b){return b-a;}),2);
  }
  function filter() {
    var q=search.value.trim().toLocaleLowerCase(), visible=0;
    rows.forEach(function(row){
      var value=original.get(row);
      var matches=(!publication.value||publication.value===value.publication)&&
        (!year.value||(year.value==="undated" ? !value.year : Number(year.value)===value.year))&&
        (!source.value||source.value===value.source)&&
        (!q||[value.publication,value.issue,value.label].join(" ").toLocaleLowerCase().includes(q));
      row.hidden=!matches; if(matches) visible++;
    });
    count.textContent=visible+" / "+rows.length+" issues";
    document.getElementById("newsstand-no-results").hidden=visible!==0;
  }
  function controls() {
    saveAll.disabled=busy||!dirty.size;
    saveAll.textContent=dirty.size?"Save "+dirty.size+" change"+(dirty.size===1?"":"s"):"Save changes";
    rows.forEach(function(row){
      row.querySelector(".newsstand-save-row").disabled=busy||!dirty.has(row);
      row.classList.toggle("is-dirty",dirty.has(row));
      row.querySelectorAll("input").forEach(function(input){input.disabled=busy;});
    });
  }
  function changed(row) {
    var value=read(row), prior=original.get(row);
    if(fields.some(function(field){return value[field]!==prior[field];})) dirty.add(row);
    else dirty.delete(row);
    controls();
  }
  async function save(targets) {
    if(busy||!targets.length) return;
    if(targets.length>500) {status.textContent="Save at most 500 edited issues at a time.";return;}
    for(var row of targets){
      for(var input of row.querySelectorAll("input")){
        if(!input.checkValidity()){
          row.hidden=false;
          input.reportValidity(); status.textContent="Correct invalid fields before saving.";return;
        }
      }
    }
    var edits=targets.map(function(row){return Object.assign({id:row.dataset.issueId,original:original.get(row)},read(row));});
    busy=true; controls(); status.textContent="Saving…";
    try{
      var response=await fetch(root.dataset.saveUrl,{method:"POST",credentials:"same-origin",
        headers:{"Content-Type":"application/json","X-CSRFToken":root.dataset.csrf},body:JSON.stringify({edits:edits})});
      var result=await response.json();
      if(!response.ok) throw Error(result.error||"Could not save metadata.");
      var byId=new Map(result.rows.map(function(r){return [r.id,r];}));
      targets.forEach(function(row){
        var value=byId.get(row.dataset.issueId);
        if(!value) return;
        row.dataset.source=value.source;
        row.querySelector(".newsstand-row-source").textContent=value.source;
        fields.forEach(function(field){row.querySelector('[name="'+field+'"]').value=value[field]??"";});
        original.set(row,read(row));dirty.delete(row);
      });
      options();filter();status.textContent="Saved "+result.count+" issue"+(result.count===1?"":"s")+".";
    }catch(error){status.textContent=error.message||"Could not save metadata. Your changes are retained.";}
    finally{busy=false;controls();}
  }
  rows.forEach(function(row){
    original.set(row,read(row));
    row.addEventListener("input",function(){changed(row);});
    row.querySelector(".newsstand-save-row").addEventListener("click",function(){save([row]);});
    row.addEventListener("keydown",function(event){
      if(event.key==="Enter"&&event.target.matches("input")&&dirty.has(row)){
        event.preventDefault();save([row]);
      }
    });
  });
  options();filter();controls();
  [publication,year,source].forEach(function(el){el.addEventListener("change",filter);});
  search.addEventListener("input",filter);
  document.getElementById("newsstand-reset").addEventListener("click",function(){
    publication.value=year.value=source.value=search.value="";filter();
  });
  saveAll.addEventListener("click",function(){save(Array.from(dirty));});
  window.addEventListener("beforeunload",function(event){if(dirty.size){event.preventDefault();event.returnValue="";}});
})();
