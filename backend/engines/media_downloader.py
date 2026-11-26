import os
import shutil
import tempfile
import yt_dlp
from pathlib import Path
from config.settings import DOWNLOADS_DIR, HTTP_PROXY, HTTPS_PROXY, YT_DLP_COOKIES
from utils.filenames import TITLE_MAX_BYTES

class YouTubeMediaDownloader:
    def __init__(self, target_directory=None):
        self.download_path = Path(target_directory) if target_directory else DOWNLOADS_DIR
        self.download_path.mkdir(parents=True, exist_ok=True)

    def download_video_and_audio(self, video_url):
        ytdlp_configuration = {
            'format': 'bestvideo+bestaudio/best',
            # .NB 按字节截断标题，否则长日文标题会撞上 255 字节的文件名上限（Errno 36）
            'outtmpl': str(self.download_path / f'%(title).{TITLE_MAX_BYTES}B.%(ext)s'),
            'proxy': HTTP_PROXY,
            'writethumbnail': True,
            'postprocessors': [
                {
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'wav',
                    'preferredquality': '192',
                },
                {
                    'key': 'FFmpegThumbnailsConvertor',
                    'format': 'jpg',
                }
            ],
            'keepvideo': True,
            'socket_timeout': 30,
            'retries': 10,
            # 'default' = yt-dlp 当前版本自己维护的客户端组合（2026.10.26 带 cookies 时是
            # web_embedded / tv_samsung / web，1080p 来自 tv_samsung），跟着 yt-dlp 升级自动换；
            # mweb 留作兜底。2026-11-19 起 mweb 的 https 格式被 SABR 收走，只写 mweb 会静默掉到 360p。
            # 显式用 tv JS variant：YouTube 2026-11-23 起的新 player 会让 main variant 的 n challenge 崩溃，
            # yt-dlp 2026.11.23 起改用 tv 修复；老版还可用 extractor_args 临时指定 tv。
            # 改这行、或往这个 dict 里加 'nocheckcertificate' 之前，先读 docs/RUNBOOK.md §5.3 ——
            # 那里有客户端取舍矩阵，以及为什么这些错法都是静默失败（不报错，只是画质掉到 360p）。
            'extractor_args': {'youtube': {
                'player_client': ['default', 'mweb'],
                'player_js_variant': ['tv'],
            }},
        }

        # yt-dlp 会把 Set-Cookie 响应写回 cookiefile，YouTube 风控时返回的匿名 Set-Cookie
        # 会逐次冲掉认证 token。所以传一个临时副本进去，让 yt-dlp 只污染副本。
        cookies_tmp = None
        if YT_DLP_COOKIES and os.path.exists(YT_DLP_COOKIES):
            fd, cookies_tmp = tempfile.mkstemp(prefix="yt-cookies-", suffix=".txt")
            os.close(fd)
            shutil.copyfile(YT_DLP_COOKIES, cookies_tmp)
            ytdlp_configuration['cookiefile'] = cookies_tmp
            print(f"🍪 Using cookies (临时副本): {cookies_tmp}", flush=True)

        try:
            with yt_dlp.YoutubeDL(ytdlp_configuration) as ytdlp_instance:
                extracted_metadata = ytdlp_instance.extract_info(video_url, download=True)

                # 使用 prepare_filename 获取 yt-dlp 实际保存（经过净化）的文件路径
                video_file_path = Path(ytdlp_instance.prepare_filename(extracted_metadata))

                # 获取净化后的标题（不含扩展名），确保后续生成的缓存文件名也是合法的
                video_title = video_file_path.stem

                # 音频文件路径根据视频路径生成（后缀改为 .wav）
                audio_file_path = video_file_path.with_suffix('.wav')

                return {
                    "title": video_title,
                    # 文件名里的标题可能被截断过，翻译 / 投稿标题要用这个完整原标题
                    "original_title": extracted_metadata.get("title") or video_title,
                    # 原文纠错拿标题和简介当人名、术语的参考（engines/source_corrector.py）
                    "description": extracted_metadata.get("description") or "",
                    "video_path": str(video_file_path),
                    "audio_path": str(audio_file_path)
                }
        finally:
            if cookies_tmp:
                try: os.unlink(cookies_tmp)
                except OSError: pass
