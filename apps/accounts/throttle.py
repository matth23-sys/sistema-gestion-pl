"""Conservative cache-backed POST limits for login and credential verification."""
import logging
from django.core.cache import cache
from django.http import HttpResponse
from django.utils.crypto import salted_hmac

logger=logging.getLogger(__name__)

def _allow(scope,value,limit,ttl):
    key='plg-limit:'+salted_hmac('plg-rate-'+scope,value,algorithm='sha256').hexdigest()
    if cache.add(key,1,timeout=ttl):
        return True
    try:
        return cache.incr(key)<=limit
    except ValueError:
        return cache.add(key,1,timeout=ttl)

class SensitivePostThrottle:
    def __init__(self,get_response): self.get_response=get_response
    def __call__(self,request):
        path=request.path_info
        if request.method=='POST' and path in {'/login/','/admin/login/','/profile/verify/start/','/profile/verify/confirm/','/reviews/'}:
            ip=request.META.get('REMOTE_ADDR','unknown')
            try:
                if path in {'/login/','/admin/login/'}:
                    identifier=request.POST.get('username','').strip().casefold()[:254]
                    # Coarse IP limit plus finer identity+IP limit; no forwarded header trust.
                    allowed=_allow('login-ip',ip,60,300) and _allow('login-user',ip+'|'+identifier,8,300)
                elif request.user.is_authenticated:
                    allowed=_allow('sensitive-'+path,str(request.user.pk),12,300)
                else:
                    allowed=_allow('sensitive-anon',ip,30,300)
            except Exception:
                logger.exception('Authentication rate-limit backend unavailable')
                return HttpResponse('Security service temporarily unavailable.',status=503)
            if not allowed:
                response=HttpResponse('Too many attempts. Try again in a few minutes.',status=429)
                response['Retry-After']='300'
                response['Cache-Control']='no-store'
                return response
        return self.get_response(request)
