(function(){
"use strict";
var filter=document.getElementById("reference-member-filter");
if(filter) filter.addEventListener("input",function(){
  var q=filter.value.trim().toLocaleLowerCase();
  document.querySelectorAll(".reference-member").forEach(function(row){row.hidden=!row.textContent.toLocaleLowerCase().includes(q);});
});
var root=document.getElementById("reference-lookup");
if(!root)return;
var button=document.getElementById("reference-lookup-button"),results=document.getElementById("reference-lookup-results"),
    query=document.getElementById("reference-lookup-query"),form=document.getElementById("reference-metadata-form");
function text(v){return typeof v==="string"||typeof v==="number"?String(v):"";}
function description(v){var doc=new DOMParser().parseFromString(text(v),"text/html");return doc.body.textContent.slice(0,10000);}
function list(v){return Array.isArray(v)?v.map(text).filter(Boolean).join(", "):text(v);}
function apply(record){
  var ids=record.identifiers||{};
  var values={title:text(record.title),authors:list(record.authors),publisher:text(record.publisher),
    published:text(record.publishedDate),isbn:text(ids.isbn||ids.ISBN||ids.isbn13||ids.isbn10),
    language:list(record.languages),description:description(record.description)};
  Object.keys(values).forEach(function(key){
    if(values[key]&&form.elements[key]) form.elements[key].value=values[key].slice(0,key==="description"?10000:key==="title"?250:500);
  });
  form.scrollIntoView({block:"nearest"});
  results.textContent="Candidate copied into the form. Review it and save metadata to apply.";
}
button.addEventListener("click",async function(){
  var q=query.value.trim();if(!q)return;
  button.disabled=true;results.textContent="Searching configured providers…";
  try{
    var response=await fetch(root.dataset.url,{method:"POST",credentials:"same-origin",
      headers:{"Content-Type":"application/x-www-form-urlencoded","X-CSRFToken":root.dataset.csrf},
      body:new URLSearchParams({query:q.slice(0,500)})});
    if(!response.ok)throw Error("Metadata lookup failed.");
    var records=await response.json();results.replaceChildren();
    if(!Array.isArray(records)||!records.length){results.textContent="No matching metadata found.";return;}
    records.slice(0,40).forEach(function(record){
      if(!record||!record.title)return;
      var row=document.createElement("div");row.className="reference-lookup-result";
      var name=document.createElement("div"),title=document.createElement("strong"),info=document.createElement("p");
      title.textContent=text(record.title);info.className="small muted";
      info.textContent=[list(record.authors),text(record.publisher),text(record.publishedDate),text(record.source&&record.source.description)].filter(Boolean).join(" · ");
      name.append(title,info);
      var choose=document.createElement("button");choose.type="button";choose.className="btn btn-sm";choose.textContent="Use metadata";
      choose.addEventListener("click",function(){apply(record);});row.append(name,choose);results.appendChild(row);
    });
  }catch(e){results.textContent=e.message||"Metadata lookup failed.";}finally{button.disabled=false;}
});
})();