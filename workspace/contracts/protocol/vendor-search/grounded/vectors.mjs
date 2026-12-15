// All text and addresses are synthetic. No cited page should be fetched.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';

const sha = s => createHash('sha256').update(s).digest('hex');
const a = 'https://alpha.invalid/article?lang=zh#p2';
const b = 'https://beta.invalid/reference';
const first = '气象记录：风向偏北。';
const second = '明天有雨。';
const id = 'ws_once';
const item = { type:'web_search_call', id, status:'completed', action:{ type:'search',
  query:'weather', sources:[{ type:'url', url:a }, { type:'url', url:a }, { type:'url', url:b }] } };
const message = { type:'message', role:'assistant', status:'completed', id:'msg_local',
  content:[{ type:'output_text', text:first + second, annotations:[] }] };
const google = { candidates:[{ index:0, finishReason:'STOP', content:{ role:'model',
  parts:[{ text:first }, { thought:true, text:'not a visible answer' }, { text:second }] },
  groundingMetadata:{
    groundingChunks:[{ web:{ uri:b, title:'Beta' } }, { web:{ uri:a, title:'Alpha' } }],
    groundingSupports:[
      { segment:{ startIndex:15, endIndex:30, text:'风向偏北。' }, groundingChunkIndices:[1,1] },
      { segment:{ partIndex:2, endIndex:15, text:second }, groundingChunkIndices:[0,1] },
    ],
  } }] };

export function vector(row, paired = false, counts) {
  const isGoogle = row === 'F090';
  assert.ok(isGoogle || row === 'F091');
  assert.ok(!paired || !isGoogle);
  const noLinks = counts === 'sourceless';
  const missing = counts === 'unattributed' || noLinks;
  const callIds = noLinks ? ['ws_third', 'ws_fourth'] : missing ? [] : paired || counts ? ['ws_first', 'ws_second'] : [id];
  const reported = counts === 'unreported' ? undefined : noLinks ? 4 : counts ? 3 : callIds.length;
  const provider = isGoogle ? 'google-grounded' : 'dashscope';
  const target = isGoogle ? 'google' : 'dashscope';
  const path = isGoogle ? '/v1beta/models/gemini-2.5-flash:generateContent' : '/compatible-mode/v1/responses';
  const content = isGoogle ? first + '[1]' + second + '[2][1]' : first + second;
  const sources = isGoogle || counts ? [{url:a,title:'Alpha'}, {url:b,title:'Beta'}] : [{url:a}, {url:b}];
  const evidence = isGoogle ? {
    original:[{partIndex:0,text:first},{partIndex:2,text:second}],
    citations:[{partIndex:0,startIndex:15,endIndex:30,related:[{chunkIndex:1,number:1}]},
      {partIndex:2,startIndex:0,endIndex:15,related:[{chunkIndex:0,number:2},{chunkIndex:1,number:1}]}],
  } : {callIds, searchCount:reported ?? callIds.length,
    countSource:reported === undefined ? 'completed-items' : 'usage.x_tools.web_search.count'};
  function respond(body, query, response) {
    if (isGoogle) {
      assert.deepEqual(body.contents,[{role:'user',parts:[{text:query}]}]);
      assert.deepEqual(body.tools,[{googleSearch:{}}]);
      const raw = JSON.stringify(google);
      response.writeHead(200, {'content-type':'application/json'}).end(raw);
      return {replySha256:sha(raw), originalSha256:sha(first+second), chunks:2, supports:2};
    }
    assert.equal(body.model, 'qwen3.8-flash'); assert.equal(body.stream,true); assert.equal(body.store,false);
    assert.deepEqual(body.tools,[{type:'web_search'}]);
    assert.deepEqual(body.include,['web_search_call.action.sources']);
    assert.equal(body.input,'Perform a web search for the query: '+query);
    const calls = callIds.map((id, i) => ({ ...item, id, action:{...item.action, query,
      sources:noLinks ? [] : counts ? [{type:'url', ...sources[i]}] : paired ? [{type:'url',url:i === 0 ? a : b}] : item.action.sources} }));
    // Only the last search is repeated. The text is repeated in full in both cases.
    const final = {id:'resp_local',object:'response',status:'completed',output:[...calls.slice(-1),message],
      ...(reported === undefined ? {} : {usage:{x_tools:{web_search:{count:reported}}}})};
    const stream = calls.flatMap((call, output_index) => [
      {type:'response.output_item.added',output_index,item:{...call,status:'in_progress'}},
      {type:'response.output_item.done',output_index,item:call},
    ]);
    stream.push(
      {type:'response.output_text.delta',item_id:message.id,output_index:calls.length,content_index:0,delta:first+second},
      {type:'response.output_item.done',output_index:calls.length,item:message},
      {type:'response.completed',response:final},
    );
    const raw = stream.map(e => 'event: '+e.type+'\r\ndata: '+JSON.stringify(e)+'\r\n\r\n').join('');
    response.writeHead(200,{'content-type':'text/event-stream'});
    const bytes = Buffer.from(raw), split = bytes.indexOf(Buffer.from(first))+1;
    response.write(bytes.subarray(0,split)); response.end(bytes.subarray(split));
    return {replySha256:sha(raw), doneIds:calls.map(call=>call.id), finalId:calls.at(-1)?.id,
      sourceCount:calls.reduce((n, call)=>n + call.action.sources.length, 0),
      reportedCount:final.usage?.x_tools.web_search.count};
  }
  return {isGoogle, provider, target, path, content, sources, evidence, respond, missing,
    reply:missing ? 'No attributable search result.' : 'Based on the sources: '+content+' [Alpha]('+a+') [Beta]('+b+')'};
}

// This API's count parameter is a result limit, not a server-side usage receipt.
export function externalSearch(url = 'https://external.invalid/observation', title = 'External') {
  const source = {url, title, snippet:'Independent reading.'};
  function respond(body, query, response) {
    assert.deepEqual(body, {query, count:2, need_content:false});
    const raw = JSON.stringify({results:[{...source,date:null}]});
    response.writeHead(200, {'content-type':'application/json'}).end(raw);
    return {replySha256:sha(raw), resultLimit:body.count};
  }
  return {provider:'deepseek-search-api', target:'api', path:'/v1/tools/search', sources:[source], respond,
    reply:'External result: ['+title+']('+source.url+')'};
}

// A second independent call in the same session. Beta changes from [2] to [1].
export function googleFollowUp(mode, batch = false) {
  assert.ok(['overlap', 'missing', 'retitled'].includes(mode));
  const missing = mode === 'missing';
  const c = 'https://gamma.invalid/report';
  // A batch deliberately moves Alpha from query one's [1] to query two's
  // [2]. Round-robin deduplication must yield Alpha, Gamma, Beta.
  const pair = batch ? [{url:c,title:'Gamma'}, {url:a,title:'Alpha'}]
    : mode === 'retitled' ? [{url:b,title:'Revised'}, {url:c,title:'Alpha'}]
    : [{url:b,title:'Beta'}, {url:c,title:'Gamma'}];
  const left = '海面平静。', right = '能见度良好。';
  const original = missing ? 'Unverified vendor text.' : left + right;
  const content = left + '[1]' + right + '[2]';
  const sources = missing ? [] : pair;
  const evidence = missing ? null : {
    original:[{partIndex:0,text:original}],
    citations:[{partIndex:0,startIndex:0,endIndex:15,related:[{chunkIndex:1,number:1}]},
      {partIndex:0,startIndex:15,endIndex:33,related:[{chunkIndex:0,number:2}]}],
  };
  function respond(body, query, response) {
    assert.deepEqual(body.contents,[{role:'user',parts:[{text:query}]}]);
    assert.deepEqual(body.tools,[{googleSearch:{}}]);
    const candidate = {index:0, finishReason:'STOP', content:{role:'model',parts:[{text:original}]}};
    if (!missing) candidate.groundingMetadata = {
      groundingChunks:[...sources].reverse().map(({url, title}) => ({web:{uri:url, title}})),
      groundingSupports:[
        {segment:{endIndex:15,text:left},groundingChunkIndices:[1]},
        {segment:{startIndex:15,endIndex:33,text:right},groundingChunkIndices:[0]},
      ],
    };
    const raw = JSON.stringify({candidates:[candidate]});
    response.writeHead(200, {'content-type':'application/json'}).end(raw);
    return {replySha256:sha(raw), originalSha256:sha(original), chunks:sources.length, supports:sources.length};
  }
  return {isGoogle:true, provider:'google-grounded', target:'google', missing, sources, evidence, respond, content:missing ? undefined : content,
    reply:missing ? 'No verifiable source for this query.' : 'Second answer: '+content+' '+sources.map(s=>'['+s.title+']('+s.url+')').join(' ')};
}

// Beta's URL changes title and number; Alpha's title moves to another URL.
// Neither a failed turn nor an explicitly selected external service owns old citations.
export function ownershipTurns(firstSearch) {
  return [firstSearch, googleFollowUp('retitled'), googleFollowUp('missing'),
    vector('F091', false, 'reported'), vector('F091', false, 'sourceless'), externalSearch(a, 'Beta'),
    vector('F091', false, 'unreported')];
}

// Expectations come from the two HTTP fixtures, never from the provider output.
export function googleBatch(mode, queries) {
  const parts = [vector('F090'), googleFollowUp(mode, true)];
  const missing = parts[1].missing;
  const sources = missing ? [] : [parts[0].sources[0], parts[1].sources[0], parts[0].sources[1]];
  const answers = parts.map(p => p.missing ? null : p.content + '\n' +
    p.sources.map((s, i) => '[' + (i + 1) + '] ' + s.url).join('\n'));
  const content = missing ? undefined : queries.map((q, i) => '### ' + q + '\n\n' + answers[i]).join('\n\n');
  const reply = missing ? 'The combined search failed.' :
    'Weather: [Alpha](' + a + ') [Beta](' + b + '). Sea: [Gamma](' + sources[1].url + ') [Alpha](' + a + ').';
  return {parts, answers, sources, content, missing, reply};
}
