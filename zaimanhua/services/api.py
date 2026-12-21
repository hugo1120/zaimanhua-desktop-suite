from __future__ import annotations

import hashlib
import os
import ssl
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context


class ApiRequestError(RuntimeError):
    """远端接口请求失败，适合向上层返回可读错误。"""


class ApiAuthenticationError(ApiRequestError):
    """远端认证已失效，应触发本地会话失效处理。"""


def _extract_api_error_message(payload: Any, default_message: str) -> str:
    if isinstance(payload, dict):
        for key in ("errmsg", "message", "msg", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    if isinstance(payload, str) and payload.strip():
        return payload.strip()
    return default_message


def _looks_like_auth_error(*, status_code: int, message: str) -> bool:
    if status_code in {401, 403}:
        return True

    normalized = str(message or "").strip().casefold()
    if not normalized:
        return False

    auth_keywords = (
        "登录",
        "未登录",
        "token",
        "授权",
        "认证",
        "expired",
        "invalid",
        "unauthorized",
        "forbidden",
    )
    return any(keyword in normalized for keyword in auth_keywords)


class CustomSSLAdapter(HTTPAdapter):
    """强制兼容旧版 SSL 协议"""

    def init_poolmanager(self, connections, maxsize, block=False):
        ctx = create_urllib3_context()
        try:
            ctx.set_ciphers('ALL:@SECLEVEL=1')
        except:
            pass
        try:
            ctx.options |= 4
        except:
            pass
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.poolmanager = urllib3.poolmanager.PoolManager(num_pools=connections, maxsize=maxsize, block=block, ssl_context=ctx)


class ZaimanhuaAPI:

    def __init__(self):
        self.base_url = 'https://v4api.zaimanhua.com/app/v1'
        self.account_url = 'https://account-api.zaimanhua.com/v1'
        self.mobile_url = 'https://m.zaimanhua.com'
        self.web_search_url = 'https://manhua.zaimanhua.com/dynamic/'
        self.token = ''
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.mount('https://', CustomSSLAdapter())
        self.session.headers.update({'User-Agent': 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36', 'Accept': 'application/json'})

    def close(self) -> None:
        self.session.close()

    def _md5_hash(self, text: str) -> str:
        return hashlib.md5(text.encode('utf-8')).hexdigest()

    def _get_headers(self, include_token: bool=True) -> Dict[str, str]:
        headers = self.session.headers.copy()
        if include_token and self.token:
            headers['authorization'] = f'Bearer {self.token}'
        return headers

    def login(self, username, password) -> bool:
        password_hashed = self._md5_hash(password)
        data = {'username': username, 'passwd': password_hashed}
        # account-api 在部分网络/代理环境下 TLS 握手失败；m 站的同源 /lpi
        # 路径是官网当前使用的登录入口，作为兜底。
        endpoints = (
            f'{self.account_url}/login/passwd',
            f'{self.mobile_url}/lpi/v1/login/passwd',
        )
        for url in endpoints:
            try:
                res = self.session.post(
                    url,
                    data=data,
                    headers=self._get_headers(False),
                    verify=False,
                    timeout=15,
                )
            except Exception as e:
                print(f'登录错误({url}): {e}')
                continue
            if res.status_code != 200:
                continue
            try:
                payload = res.json()
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get('errno') == 0:
                user = (payload.get('data') or {}).get('user') or {}
                token = str(user.get('token') or '')
                if token:
                    self.token = token
                    return True
            # 当前入口可达但登录未成功，继续尝试下一个入口。
        return False

    def get_manga_detail(self, manga_id: str) -> Dict[str, Any]:
        try:
            url = f'{self.base_url}/comic/detail/{manga_id}?_v=2.2.5'
            return self.session.get(url, headers=self._get_headers(), verify=False).json()
        except:
            return {}

    @staticmethod
    def _parse_search_item(item: Dict[str, Any], status_label: str) -> Optional[Dict[str, str]]:
        mid = item.get('id') or item.get('comic_id')
        title = item.get('title')
        if not mid or not title:
            return None

        authors = item.get('authors')
        if isinstance(authors, list):
            author_str = ','.join(
                str(author.get('tag_name') or '').strip()
                for author in authors
                if isinstance(author, dict) and author.get('tag_name')
            )
        else:
            author_str = str(authors or '').strip()

        raw_status = item.get('status')
        if isinstance(raw_status, list):
            status_text = status_label
        else:
            status_text = str(raw_status or '').strip()

        return {
            'title': str(title),
            'id': str(mid),
            'author': author_str,
            'source': 'api',
            'status': status_text,
            'cover_url': str(item.get('cover') or ''),
        }

    def search_api(self, keyword: str) -> List[Dict[str, str]]:
        """API 搜索（官网当前接口 /app/v1/search/index）"""
        query = urlencode({'keyword': keyword, 'source': 0, 'page': 1, 'size': 20})
        endpoints = (
            f'{self.base_url}/search/index?{query}',
            # 同源代理路径，v4api 不可达时兜底（官网前端就是走 m 站 /api）
            f'{self.mobile_url}/api/app/v1/search/index?{query}',
        )
        for url in endpoints:
            try:
                res = self.session.get(url, headers=self._get_headers(), verify=False, timeout=10)
            except Exception as e:
                print(f'API Search Error({url}): {e}')
                continue
            if res.status_code != 200:
                continue
            try:
                data = res.json()
            except Exception:
                continue
            if not isinstance(data, dict) or data.get('errno') != 0:
                continue
            payload = data.get('data') or {}
            rows = payload.get('list') if isinstance(payload, dict) else None
            if rows is None and isinstance(payload, dict):
                # 兼容旧接口的 data.data 结构
                rows = payload.get('data')
            if not isinstance(rows, list):
                continue

            results = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                parsed = self._parse_search_item(item, self.get_status_label(item.get('status') or []) or '')
                if parsed:
                    results.append(parsed)
            return results
        return []

    def search_web_scrape(self, keyword: str) -> List[Dict[str, str]]:
        """保留的手动网页爬虫；不再作为 API 搜索的自动 fallback。"""
        results = []
        clean_kw = keyword.replace('_', ' ').strip()
        target_url = self.web_search_url + clean_kw
        try:
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36', 'Referer': 'https://manhua.zaimanhua.com/'}
            res = self.session.get(target_url, headers=headers, verify=False, timeout=10)
            res.encoding = 'utf-8'
            if res.status_code == 200:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(res.text, 'html.parser')
                items = soup.select('p.title > a[href^="/details/"]')
                count = 0
                for a in items:
                    if count >= 100:
                        break
                    title = a.get('title', '').strip() or a.get_text().strip()
                    href = a.get('href', '')
                    mid = href.rstrip('/').split('/')[-1]
                    item_node = a.find_parent('li')
                    author = ''
                    if item_node is not None:
                        author_node = item_node.select_one('p.auth')
                        if author_node is not None:
                            author = author_node.get_text(' ', strip=True)
                    if title and mid:
                        if not any((d['id'] == mid for d in results)):
                            results.append({'title': title, 'id': mid, 'author': author, 'source': 'web'})
                            count += 1
        except Exception as e:
            print(f'Web Search Error: {e}')
        return results

    def search_dynamic(self, keyword: str) -> List[Dict[str, str]]:
        """解析搜索结果 + ID智能识别 + API优先"""
        results = []
        if keyword.isdigit():
            detail = self.get_manga_detail(keyword)
            if detail and detail.get('errno') == 0:
                real_title = detail['data']['data'].get('title', f'ID: {keyword}')
                results.append({'title': real_title, 'id': keyword, 'source': 'id_match'})
            else:
                results.append({'title': f'ID: {keyword}', 'id': keyword, 'source': 'id_guess'})
        api_results = self.search_api(keyword)
        if api_results:
            results.extend(api_results)
        # 不再回退到 manhua.zaimanhua.com 的网页爬取：该域名在常见代理
        # 分流下 TLS 握手失败，且官网已提供 /search/index 接口替代。
        return results

    def get_chapter_images(self, manga_id: str, chapter_id: str) -> Dict[str, Any]:
        """获取章节图片列表 (参考 Tachiyomi 扩展实现)"""
        try:
            url = f'{self.base_url}/comic/chapter/{manga_id}/{chapter_id}?_v=2.2.5'
            headers = self._get_headers()
            headers['Platform'] = 'h5'
            result = self.session.get(url, headers=headers, verify=False).json()
            data = result.get('data', {}).get('data', {})
            page_urls = data.get('page_url') or data.get('page_url_hd') or []
            if page_urls and not data.get('page_url'):
                data['page_url'] = page_urls
            can_read = data.get('canRead', True)
            if can_read == False or can_read == 0:
                print(f'[权限不足] 章节 {chapter_id} 需要升级账号等级')
                return {'errno': -1, 'errmsg': '用户权限不足，请升级账号等级'}
            return result
        except Exception as e:
            print(f'获取章节图片失败: {e}')
            return {}

    def _get_image_extension(self, data: bytes, url: str) -> str:
        if '.' in url:
            ext = url.split('.')[-1].split('?')[0].lower()
            if ext in ['jpg', 'jpeg', 'png', 'webp', 'gif']:
                return '.jpg' if ext == 'jpeg' else f'.{ext}'
        if data.startswith(b'\xff\xd8\xff'):
            return '.jpg'
        if data.startswith(b'\x89PNG'):
            return '.png'
        if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
            return '.webp'
        if data.startswith(b'GIF87a') or data.startswith(b'GIF89a'):
            return '.gif'
        return '.jpg'

    def download_image_content(self, url: str) -> Optional[bytes]:
        headers = {'User-Agent': 'Mozilla/5.0', 'Referer': self.mobile_url}
        for attempt in range(3):
            try:
                res = self.session.get(url, headers=headers, timeout=15, verify=False)
                if res.status_code == 200:
                    return res.content
            except Exception:
                pass
            if attempt < 2:
                time.sleep(0.5)
        return None

    def _sanitize(self, name: str) -> str:
        return ''.join([c if c not in '<>:"/\\|?*' else '_' for c in name]).strip()

    def download_cover(self, url: str, folder_path: str, filename: str):
        """下载封面并保存 (如果有过一次就不要在求封面了)"""
        if not url:
            return
        try:
            full_path = os.path.join(folder_path, filename)
            if os.path.exists(full_path):
                return
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36', 'Referer': 'https://manhua.zaimanhua.com/'}
            res = self.session.get(url, headers=headers, timeout=10, verify=False)
            if res.status_code == 200:
                with open(full_path, 'wb') as f:
                    f.write(res.content)
        except Exception as e:
            print(f'Cover download failed: {e}')

    def get_status_label(self, tags: list) -> str:
        """解析状态标签"""
        for t in tags:
            try:
                tid = int(t.get('tag_id', 0))
                if tid == 2310:
                    return '已完结'
                if tid == 2309:
                    return '连载中'
            except:
                pass

    def get_recent_updates_raw(self, page: int=1) -> List[Dict[str, Any]]:
        """获取最近更新原始数据，失败时抛出异常供上层判定。"""
        page_number = int(page or 1)
        if page_number < 1:
            page_number = 1

        url = f'{self.base_url}/comic/update/list/0/{page_number}'
        try:
            res = self.session.get(url, headers=self._get_headers(), verify=False, timeout=8)
        except requests.RequestException as exc:
            raise ApiRequestError("最近更新加载失败，请稍后重试") from exc

        if res.status_code in {401, 403}:
            raise ApiAuthenticationError("登录已失效，请重新登录")
        if res.status_code >= 400:
            raise ApiRequestError("最近更新加载失败，请稍后重试")

        try:
            payload = res.json()
        except ValueError as exc:
            raise ApiRequestError("最近更新接口返回格式异常") from exc

        if not isinstance(payload, dict):
            raise ApiRequestError("最近更新接口返回格式异常")

        errno = payload.get('errno')
        if errno not in (None, 0):
            message = _extract_api_error_message(payload, f"recent updates api errno={errno}")
            if _looks_like_auth_error(status_code=res.status_code, message=message):
                raise ApiAuthenticationError("登录已失效，请重新登录")
            raise ApiRequestError(message)

        raw_data = payload.get('data')
        if not isinstance(raw_data, list):
            return []

        normalized: List[Dict[str, Any]] = []
        for item in raw_data:
            if not isinstance(item, dict):
                continue
            mid = item.get('comic_id')
            if not mid or mid == 0:
                mid = item.get('id')
            if not mid:
                continue
            normalized_item = dict(item)
            normalized_item['id'] = str(mid)
            normalized_item['title'] = str(item.get('title') or item.get('name') or '')
            try:
                normalized_item['last_updatetime'] = int(item.get('last_updatetime') or 0)
            except (TypeError, ValueError):
                normalized_item['last_updatetime'] = 0
            normalized.append(normalized_item)
        return normalized

    def get_recent_updates(self, page: int=1) -> List[Dict[str, Any]]:
        """获取最近更新 (V10 Feature)"""
        results = []
        try:
            raw_data = self.get_recent_updates_raw(page)
            for item in raw_data:
                cover = item.get('cover')
                authors = item.get('authors', '')
                status = item.get('status', '')
                last_ch = item.get('last_update_chapter_name', '')
                ts = item.get('last_updatetime', 0)
                import datetime
                time_str = ''
                if ts:
                    try:
                        dt = datetime.datetime.fromtimestamp(int(ts))
                        time_str = dt.strftime('%Y-%m-%d %H:%M')
                    except:
                        pass
                results.append({'id': str(item.get('id') or ''), 'title': str(item.get('title') or ''), 'cover': cover, 'author': authors, 'status': status, 'latest': last_ch, 'time': time_str})
        except Exception as e:
            print(f'Recent Updates Error: {e}')
        return results
