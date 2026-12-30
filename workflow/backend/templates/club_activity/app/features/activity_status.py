from app import db
from app.registry import Response
from datetime import datetime, timedelta
import hashlib, json, re

def register(registry):
    registry.add('PUT', '/api/activity_status/cancel', handler)

def handler(params, query, body):
    activity_id = body.get('activity_id')
    if not activity_id:
        return Response(json.dumps({'error': 'Missing activity_id parameter.'}, ensure_ascii=False), status=400)
    
    activity = db.first('activity', activity_id=activity_id)
    if not activity:
        return Response(json.dumps({'error': 'Activity not found.'}, ensure_ascii=False), status=400)
    
    if activity['status'] != '活跃':
        return Response(json.dumps({'error': 'Activity is not active.'}, ensure_ascii=False), status=400)
    
    # Cancel the activity
    db.put('activity', {'status': '取消'}, id=activity_id)
    
    # Release the capacity
    registration_count = len(db.find('registration', activity_id=activity_id))
    db.put('activity', {'capacity': activity['capacity'] + registration_count}, id=activity_id)
    
    return {'ok': True, 'activity_id': activity_id}