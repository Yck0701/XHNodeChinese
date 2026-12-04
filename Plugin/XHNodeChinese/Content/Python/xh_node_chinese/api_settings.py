"""Window-friendly API settings. No requests occur while reading or saving."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from . import core

PRESETS = {
    'deepseek': {'endpoint':'https://api.deepseek.com/chat/completions', 'model':'deepseek-flash'},
    'doubao': {'endpoint':'https://ark.cn-beijing.volces.com/api/v3/chat/completions', 'model':''},
    'custom': {'endpoint':'', 'model':''},
}
LABELS = {
    'deepseek':'DeepSeek（通常只需填密钥）',
    'doubao':'豆包 / 火山方舟',
    'custom':'其他兼容 API / 本机服务',
}


def path(save):
    return Path(save)/'TranslationAPI.json'


def load(save, preset='deepseek'):
    """The returned key stays inside the local window; never log this object."""
    if preset not in PRESETS:raise ValueError('请选择支持的 API 服务。')
    file=path(save)
    values=json.loads(file.read_text(encoding='utf-8-sig')) if file.exists() else {}
    if not isinstance(values,dict):raise ValueError('API 配置格式无效，请在设置窗口重新填写。')
    endpoint=str(values.get('endpoint','')).strip()
    provider=values.get('provider')
    if provider not in PRESETS:
        try:host=urlsplit(endpoint).hostname
        except ValueError:host=None
        provider=next((name for name,item in PRESETS.items()
                       if item['endpoint'] and urlsplit(item['endpoint']).hostname==host),None)
    provider=provider or ('custom' if endpoint else preset)
    result=dict(PRESETS[provider]);result.update(values);result['provider']=provider
    result.setdefault('api_key','');result.setdefault('api_key_env','')
    if not isinstance(result['api_key'],str) or not isinstance(result['api_key_env'],str):
        raise ValueError('API 密钥配置格式无效，请检查本机配置。')
    result.setdefault('timeout_seconds',90);result.setdefault('concurrency',2)
    extra=result.get('extra_body',{})
    thinking=extra.get('thinking',{}) if isinstance(extra,dict) else {}
    result.setdefault('fast_mode',not(isinstance(thinking,dict) and thinking.get('type')=='enabled'))
    return result


def endpoint_url(value, provider='custom'):
    text=str(value or '').strip() or PRESETS[provider]['endpoint']
    if not text:raise ValueError('请填写 API 服务地址。')
    try:
        url=urlsplit(text)
        valid=(url.scheme=='https' or (url.scheme=='http' and url.hostname in ('localhost','127.0.0.1','::1')))
        if not valid or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError()
        # Trigger validation of malformed ports without printing the input URL.
        url.port
    except ValueError:
        raise ValueError('服务地址需为 HTTPS；本机可用 localhost HTTP。不要把密钥放进地址。') from None
    part=url.path.rstrip('/')
    if not part.endswith('/chat/completions'):
        part+=( '/v1/chat/completions' if not part and provider=='custom' else '/chat/completions')
    return urlunsplit((url.scheme,url.netloc,part,'',''))


def normalize(values):
    if not isinstance(values,dict):raise ValueError('API 配置格式无效。')
    provider=values.get('provider','custom')
    if provider not in PRESETS:raise ValueError('请选择支持的 API 服务。')
    endpoint=endpoint_url(values.get('endpoint',''),provider)
    model=str(values.get('model','')).strip() or PRESETS[provider]['model']
    if not model:raise ValueError('请填写服务商提供的模型 ID 或推理接入点 ID。')
    if any(c in model for c in '\r\n\0') or len(model)>300:raise ValueError('模型 ID 格式无效。')
    env=values.get('api_key_env','')
    if not isinstance(env,str):raise ValueError('密钥环境变量名称无效。')
    key=os.environ.get(env,'') or values.get('api_key','')
    if not isinstance(key,str) or not key.strip():raise ValueError('请粘贴 API 密钥。')
    if any(c in key for c in '\r\n\0') or len(key)>8192:raise ValueError('API 密钥格式无效，不能包含换行。')
    extra=values.get('extra_body',{})
    if not isinstance(extra,dict) or set(extra)&{'model','messages','stream','tools','tool_choice'}:
        raise ValueError('高级参数不能覆盖模型、消息、流式或工具调用设置。')
    extra=dict(extra)
    if values.get('fast_mode',True) and urlsplit(endpoint).hostname in ('api.deepseek.com','ark.cn-beijing.volces.com'):
        extra['thinking']={'type':'disabled'}
    try:
        timeout=max(10,min(180,int(values.get('timeout_seconds',90))))
        concurrency=max(1,min(4,int(values.get('concurrency',2))))
    except (TypeError,ValueError,OverflowError):raise ValueError('超时和并发数请填写数字。') from None
    return dict(endpoint=endpoint,model=model,api_key=key.strip(),extra_body=extra,
                timeout_seconds=timeout,concurrency=concurrency)


def save(save_dir, values):
    checked=normalize(values)
    result=dict(values)
    for name in ('endpoint','model','extra_body','timeout_seconds','concurrency'):
        result[name]=checked[name]
    # Keep environment-based configurations environment-based; never write the
    # resolved environment secret or a backup of it to disk.
    file=path(save_dir);core.write_json(file,result)
    return file


def safe_error(error, key=''):
    message=str(error)
    if key:message=message.replace(str(key),'[密钥已隐藏]')
    return message[:600]


def test_connection(values, transport=None):
    """Explicit user button only; send one fixed synthetic term, not project text."""
    from . import multi_translate
    checked=normalize(values)
    batch={'request_id':'connection-test','items':[{'id':'1','kind':'term','source':'Sprite Size'}]}
    started=time.perf_counter()
    try:
        data=(transport or multi_translate.api_translate)(checked,batch)
        multi_translate.validate_batch(batch,data)
    except Exception as error:
        raise RuntimeError(safe_error(error,checked['api_key'])) from None
    return '连接与译文格式检查通过，用时 '+format(time.perf_counter()-started,'.1f')+' 秒。'
