"""HTTP routes for local immutable head reviews."""
import re
P='/api/reconstruction/jobs/([a-f0-9]{32})'

def get(handler,path):
    review=handler.server.backend.head_reviews
    match=re.fullmatch(P+'/review/hair/(r\d{3,5})',path)
    if match:handler.response(200,review.hair(match[1],match[2]));return True
    match=re.fullmatch(P+'/review',path)
    if match:handler.response(200,review.open(match[1]));return True
    match=re.fullmatch(P+'/adjustments/([a-f0-9]{32})',path)
    if match:handler.response(200,review.adjustment(match[1],match[2]));return True
    return False

def post(handler,path,body):
    review=handler.server.backend.head_reviews
    match=re.fullmatch(P+'/(review/select|accept|adjustments|agent)',path)
    if match:
        jid,action=match[1],match[2]
        if not isinstance(body,dict):raise ValueError('expected object')
        if action in {'accept','review/select'}:
            if set(body)!={'revision_id'}:raise ValueError('需要选中的版本 ID')
            value=review.accept(jid,body['revision_id']) if action=='accept' else review.select(jid,body['revision_id'])
        else:value=review.adjust(jid,body,agent=action=='agent')
        handler.response(202 if action in {'adjustments','agent'} else 200,value);return True
    match=re.fullmatch(P+'/adjustments/([a-f0-9]{32})/cancel',path)
    if match:
        if body!={}:raise ValueError('expected empty object')
        handler.response(200,review.cancel(match[1],match[2]));return True
    return False
