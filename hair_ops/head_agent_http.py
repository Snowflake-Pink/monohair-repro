"""Configurable head Agent HTTP protocols; no default endpoint or media upload.

``head_agent`` local settings: enabled, provider (openai_chat, openai_responses,
team_http), endpoint (FULL POST URL), model (required for OpenAI protocols),
api_key_env (optional Bearer token environment-variable name), max_turns (1..16),
timeout (1..120 seconds per request), max_tool_calls and max_candidates.

team_http v1 request: {schema_version:'1.0', request, head_summary, observations,
tools:[{name,description,inputSchema}, ...]}. Response: {operations:[bounded
head operations, ...], message:optional string}. Operations run locally through
preview/evaluate/compare/select. Selection is for review, never publication.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .head_agent import HeadReviewSession, INSTRUCTIONS, TOOL_SPECS, _event, _limit, _safe_text
from .head_review import operation
from .reconstruction_jobs import atomic_json

PROVIDERS = {'openai_chat','openai_responses','team_http'}
MAX_RESPONSE = 2*1024*1024
MAX_REQUEST = 512*1024


def settings(value):
    """Validate configuration without network access or secret-bearing diagnostics."""
    if not isinstance(value,dict) or value.get('provider') not in PROVIDERS:
        raise ValueError('请配置受支持的头部 Agent HTTP provider')
    endpoint=value.get('endpoint')
    if not isinstance(endpoint,str) or not endpoint or len(endpoint)>4096 or any(c.isspace() for c in endpoint):
        raise ValueError('请在本机配置 head_agent.endpoint 完整 HTTP 接口地址')
    try:
        url=urlsplit(endpoint)
        if url.scheme not in {'http','https'} or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError()
        url.port
    except ValueError:
        raise ValueError('head_agent.endpoint 必须是无内嵌凭据的 HTTP/HTTPS 接口地址') from None
    model=value.get('model')
    if value['provider']!='team_http' and (not isinstance(model,str) or not 1<=len(model)<=200):
        raise ValueError('请配置 head_agent.model，HTTP 模式不会猜测模型名')
    _limit(value,'max_turns',8,16)
    _limit(value,'max_tool_calls',24,100)
    _limit(value,'max_candidates',4,12)
    timeout=value.get('timeout',90)
    if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or not 1<=timeout<=120:
        raise ValueError('HTTP head_agent.timeout 必须在 1–120 秒之间')
    variable=value.get('api_key_env')
    if variable is not None:
        if not isinstance(variable,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',variable):
            raise ValueError('head_agent.api_key_env 必须是环境变量名')
        if not os.environ.get(variable):
            raise ValueError('头部 Agent 指定的 API 凭据环境变量尚未设置')
        if any(c in os.environ[variable] for c in '\r\n'):
            raise ValueError('头部 Agent API 凭据格式无效')
    return dict(value)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None


def _text(value,secret='',maximum=1000):
    if not isinstance(value,str):
        return ''
    if secret:
        value=value.replace(secret,'<redacted>')
    return _safe_text(value,maximum)


def _redact(value,secret):
    if not secret:
        return value
    if isinstance(value,str):
        return value.replace(secret,'<redacted>')
    if isinstance(value,list):
        return [_redact(item,secret) for item in value]
    if isinstance(value,dict):
        return {_redact(key,secret):_redact(item,secret) for key,item in value.items()}
    return value


def _post(options,payload,secret):
    encoded=json.dumps(_redact(payload,secret),ensure_ascii=False,allow_nan=False).encode('utf-8')
    if len(encoded)>MAX_REQUEST:
        raise ValueError('Agent 请求已超过结构化上下文上限；保留原版本')
    headers={'Content-Type':'application/json','Accept':'application/json','Accept-Encoding':'identity'}
    if secret:
        headers['Authorization']='Bearer '+secret
    request=Request(options['endpoint'],data=encoded,headers=headers,method='POST')
    timeout=options.get('timeout',90)
    began=time.monotonic()
    try:
        with build_opener(NoRedirect()).open(request,timeout=timeout) as response:
            length=response.headers.get('Content-Length')
            if length:
                if not length.isdigit():
                    raise ValueError('Agent HTTP 响应头格式无效')
                if int(length)>MAX_RESPONSE:
                    raise ValueError('Agent HTTP 响应超过 2 MiB 上限')
            data=bytearray()
            while len(data)<=MAX_RESPONSE:
                remaining=timeout-(time.monotonic()-began)
                if remaining<=0:
                    raise TimeoutError()
                # Bound each read by the remaining request deadline, including
                # slowly streamed responses. HTTPResponse exposes the live socket.
                raw=getattr(getattr(response,'fp',None),'raw',None)
                transport=getattr(raw,'_sock',None)
                if transport is not None:
                    transport.settimeout(remaining)
                part=response.read1(min(65536,MAX_RESPONSE+1-len(data)))
                if not part:
                    break
                data.extend(part)
            if len(data)>MAX_RESPONSE:
                raise ValueError('Agent HTTP 响应超过 2 MiB 上限')
    except HTTPError as error:
        code=error.code
        error.close()
        raise ValueError(f'Agent HTTP 请求失败（状态 {code}）；未切换其他提供者') from None
    except (URLError,OSError,TimeoutError):
        raise ValueError('Agent HTTP 连接失败或超时；未切换其他提供者') from None
    try:
        result=json.loads(bytes(data).decode('utf-8'))
    except (ValueError,UnicodeError):
        raise ValueError('Agent HTTP 未返回有效 JSON 对象') from None
    if not isinstance(result,dict):
        raise ValueError('Agent HTTP 未返回有效 JSON 对象')
    return result


def _require(payload,secret):
    if not payload.get('ok'):
        raise ValueError(_text(payload.get('error','本地头部工具执行失败'),secret,800))
    return payload


def _tools():
    return [{'name':name,**copy.deepcopy(spec)} for name,spec in TOOL_SPECS.items()]


def _chat_tools():
    return [{'type':'function','function':{'name':name,'description':spec['description'],
            'parameters':copy.deepcopy(spec['inputSchema'])}} for name,spec in TOOL_SPECS.items()]


def _response_tools():
    return [{'type':'function','name':name,'description':spec['description'],
             'parameters':copy.deepcopy(spec['inputSchema'])} for name,spec in TOOL_SPECS.items()]


def _arguments(raw):
    if not isinstance(raw,str) or len(raw)>16384:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _call_id(value):
    if not isinstance(value,str) or not 1<=len(value)<=200 or any(c.isspace() for c in value):
        raise ValueError('Agent 返回了无效的工具调用 ID')
    return value


def _tool_call(session,name,arguments,secret):
    if not isinstance(name,str) or len(name)>100:
        raise ValueError('Agent 返回了无效的工具名')
    payload=session.call(name,_arguments(arguments))
    if isinstance(payload.get('error'),str):
        payload['error']=_text(payload['error'],secret,800)
    return json.dumps(payload,ensure_ascii=False,allow_nan=False)


def _message(text,secret):
    text=_text(text,secret)
    if text:
        _event(kind='agent_message',message=text)
    return text


def _team(options,summary,session,secret):
    payload={'schema_version':'1.0',**summary,'tools':_tools()}
    reply=_post(options,payload,secret)
    if set(reply)-{'schema_version','operations','message'} or reply.get('schema_version','1.0')!='1.0':
        raise ValueError('组内 Agent 返回了不支持的 v1 响应格式')
    if 'message' in reply and not isinstance(reply['message'],str):
        raise ValueError('组内 Agent message 必须是文本')
    text=_message(reply.get('message',''),secret)
    operations=reply.get('operations')
    if not isinstance(operations,list) or len(operations)>session.max_candidates:
        raise ValueError('组内 Agent 返回的 operations 必须是有界局部操作列表')
    # Validate every operation before the first local edit.
    try:
        operations=[operation(op) for op in operations]
    except ValueError as error:
        raise ValueError(_text(str(error),secret)) from None
    if len(session.calls)+4*len(operations)>session.max_calls:
        raise ValueError('组内 Agent 操作数量超过本机会话工具预算')
    for op in operations:
        preview=_require(session.call('preview_head_adjustment',{'operation':op}),secret)
        candidate=preview['candidate']
        _require(session.call('evaluate_head_revision',{'candidate':candidate}),secret)
        _require(session.call('compare_head_revisions',{'left':'original','right':candidate}),secret)
        _require(session.call('select_review_revision',{'candidate':candidate}),secret)
    return text


def _openai(options,summary,session,secret):
    provider=options['provider']
    prompt=json.dumps(summary,ensure_ascii=False,allow_nan=False)
    conversation=([{'role':'system','content':INSTRUCTIONS}, {'role':'user','content':prompt}]
                  if provider=='openai_chat' else [{'role':'user','content':prompt}])
    last_text=''
    seen=set()
    for turn in range(options.get('max_turns',8)):
        _event(kind='agent',message=f'请求配置的 Agent 接口，第 {turn+1} 轮',progress=None)
        if provider=='openai_chat':
            reply=_post(options,{'model':options['model'],'messages':conversation,'tools':_chat_tools(),
                                 'tool_choice':'auto','stream':False},secret)
            choices=reply.get('choices')
            if not isinstance(choices,list) or not choices or not isinstance(choices[0],dict):
                raise ValueError('Agent Chat 响应缺少 choices')
            message=choices[0].get('message')
            if not isinstance(message,dict):
                raise ValueError('Agent Chat 响应缺少 message')
            content=message.get('content')
            if isinstance(content,list):
                content=' '.join(item.get('text','') for item in content if isinstance(item,dict) and isinstance(item.get('text'),str))
            last_text=_message(content,secret) or last_text
            calls=message.get('tool_calls') or []
            if not isinstance(calls,list) or len(calls)>session.max_calls-len(session.calls):
                raise ValueError('Agent 工具调用超出本地预算或格式无效')
            if not calls:
                return last_text
            normal=[]
            for call in calls:
                if not isinstance(call,dict) or call.get('type')!='function' or not isinstance(call.get('function'),dict):
                    raise ValueError('Agent Chat 工具调用格式无效')
                ident=_call_id(call.get('id'))
                if ident in seen:
                    raise ValueError('Agent 工具调用 ID 重复')
                seen.add(ident)
                fn=call['function']
                name,args=fn.get('name'),fn.get('arguments')
                output=_tool_call(session,name,args,secret)
                normal.append((ident,name,args,output))
            conversation.append({'role':'assistant','content':last_text or None,'tool_calls':[
                {'id':ident,'type':'function','function':{'name':name,'arguments':args}}
                for ident,name,args,_ in normal]})
            conversation.extend({'role':'tool','tool_call_id':ident,'content':output} for ident,_,_,output in normal)
        else:
            reply=_post(options,{'model':options['model'],'instructions':INSTRUCTIONS,'input':conversation,
                                 'tools':_response_tools(),'tool_choice':'auto','stream':False,'store':False},secret)
            output=reply.get('output')
            if not isinstance(output,list):
                raise ValueError('Agent Responses 响应缺少 output')
            calls=[item for item in output if isinstance(item,dict) and item.get('type')=='function_call']
            if len(calls)>session.max_calls-len(session.calls):
                raise ValueError('Agent 工具调用超出本地预算')
            for item in output:
                if not isinstance(item,dict):
                    raise ValueError('Agent Responses output 项无效')
                if item.get('type')=='message':
                    content=item.get('content',[])
                    if not isinstance(content,list):
                        raise ValueError('Agent Responses 消息格式无效')
                    text=' '.join(part.get('text',part.get('refusal','')) for part in content if isinstance(part,dict)
                                  and isinstance(part.get('text',part.get('refusal','')),str))
                    last_text=_message(text,secret) or last_text
                elif item.get('type')=='reasoning':
                    # Preserve provider reasoning continuity, never local media.
                    conversation.append({k:v for k,v in item.items() if k in {'type','id','summary','encrypted_content'}})
            if not calls:
                return last_text
            results=[]
            for call in calls:
                ident=_call_id(call.get('call_id'))
                if ident in seen:
                    raise ValueError('Agent 工具调用 ID 重复')
                seen.add(ident)
                name,args=call.get('name'),call.get('arguments')
                result=_tool_call(session,name,args,secret)
                conversation.append({'type':'function_call','call_id':ident,'name':name,'arguments':args})
                results.append({'type':'function_call_output','call_id':ident,'output':result})
            conversation.extend(results)
    raise ValueError('Agent 已达到本机设置的最大调用轮数；保留原版本')


def worker(config_path):
    config=json.loads(Path(config_path).read_text())
    options=settings(config.get('head_agent'))
    secret=os.environ.get(options.get('api_key_env',''),'')
    out=Path(config['folder']).resolve();agent=out/'agent'
    agent.mkdir(mode=0o700,parents=True,exist_ok=False)
    def emit(**event):
        if 'message' in event:
            event['message']=_text(event['message'],secret)
        _event(**_redact(event,secret))
    session=HeadReviewSession(dict(config,folder=str(agent),candidate_root=str(out/'candidates')),emit=emit)
    summary={'request':_text(config['request'],secret,2000),
             'head_summary':_require(session.call('inspect_head',{}),secret),
             'observations':_require(session.call('inspect_observations',{}),secret)}
    text=(_team(options,summary,session,secret) if options['provider']=='team_http'
          else _openai(options,summary,session,secret))
    try:
        result=session.result()
    except ValueError as error:
        raise ValueError(str(error)+('：'+text if text else '')) from None
    result['report']=dict(result['report'],agent_tool_calls=len(session.calls))
    atomic_json(out/'result.json',result)
    _event(kind='agent',message='Agent 候选已就绪，等待用户对比确认',progress=1.)
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['worker'])
    parser.add_argument('config')
    args=parser.parse_args(argv)
    worker(args.config)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
