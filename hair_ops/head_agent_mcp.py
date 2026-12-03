"""Strict stdio MCP transport exposing only head review tools, never media."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

from .head_agent import HeadReviewSession, TOOL_SPECS

PROTOCOL = '2025-06-18'


class Server:
    def __init__(self, session):
        self.session = session

    @staticmethod
    def error(ident, code, message):
        return {'jsonrpc':'2.0','id':ident,'error':{'code':code,'message':message}}

    def handle(self, message):
        if not isinstance(message,dict):
            return self.error(None,-32600,'invalid request')
        ident = message.get('id')
        if message.get('jsonrpc')!='2.0' or not isinstance(message.get('method'),str):
            return self.error(ident,-32600,'invalid request')
        if ident is None:
            return None
        method, params = message['method'], message.get('params',{})
        if not isinstance(params,dict):
            return self.error(ident,-32602,'params must be an object')
        if method == 'initialize':
            result={'protocolVersion':params.get('protocolVersion',PROTOCOL),
                    'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'head-review','version':'1.0'}}
        elif method == 'ping':
            result={}
        elif method == 'tools/list':
            if params:
                return self.error(ident,-32602,'tool listing takes no parameters')
            result={'tools':[{'name':name, **spec} for name,spec in TOOL_SPECS.items()]}
        elif method == 'tools/call':
            if set(params)-{'name','arguments','_meta'} or not isinstance(params.get('name'),str):
                return self.error(ident,-32602,'invalid tool call')
            payload=self.session.call(params['name'], params.get('arguments',{}))
            result={'content':[{'type':'text','text':json.dumps(payload,ensure_ascii=False,allow_nan=False)}],
                    'isError':not payload['ok']}
        else:
            return self.error(ident,-32601,'method not found')
        return {'jsonrpc':'2.0','id':ident,'result':result}


def serve(session, stdin, stdout):
    server=Server(session)
    for line in stdin:
        if not line.strip():
            continue
        try:
            message=json.loads(line)
        except (ValueError, TypeError):
            response=server.error(None,-32700,'parse error')
        else:
            response=server.handle(message)
        if response is not None:
            stdout.write(json.dumps(response,ensure_ascii=False,allow_nan=False)+'\n')
            stdout.flush()
    return server


def main(argv=None):
    parser=argparse.ArgumentParser(description='Head review MCP tools; no accept/publish tool')
    parser.add_argument('--config',required=True)
    args=parser.parse_args(argv)
    config=json.loads(Path(args.config).read_text())
    protocol=sys.stdout
    sys.stdout=sys.stderr
    session=HeadReviewSession(config)
    serve(session,sys.stdin,protocol)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
