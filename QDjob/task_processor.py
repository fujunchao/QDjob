"""按用户执行任务。只依赖标准库，与客户端、网页及推送实现分离。"""

from __future__ import annotations

import logging
import random
import time
from datetime import date
from typing import Callable


logger = logging.getLogger("Qidian")

# 按实际执行顺序登记。阅读和周日兑换有前置条件，章节卡汇总最后执行。
TASK_METHODS = {
    "签到任务": "qdsign",
    "激励碎片任务": "advjob",
    "章节卡任务": "exadvjob",
    "广告加点任务": "reading_advjob",
    "天降福利任务": "dialog_advjob",
    "游戏中心任务": "do_game",
    "每日抽奖任务": "lottery",
    "阅读时长上报": "readtime_report",
    "每周自动兑换章节卡": "weekly_exchange_card",
    "章节卡信息推送": "get_readcard_status",
}


class TaskProcessor:
    """任务处理器"""

    def __init__(self, client, user, retry_attempts: int = 3):
        self.client = client
        self.user = user
        self.task_results = {}
        self.retry_attempts = retry_attempts

    def run_task(self, task_name: str, task_func: Callable) -> bool:
        """返回值表示是否继续当前用户的下一项任务。"""
        if not self.user.tasks.get(task_name, False):
            logger.info(f"任务[{task_name}]已禁用，跳过执行")
            return True

        logger.info(f"开始执行任务: {task_name}")
        self.client.reset_timeout_state()
        for attempt in range(1, self.retry_attempts + 1):
            logger.info(f"开始第{attempt}次尝试")
            try:
                result = task_func()

                # 接口超时后，停止当前用户的后续任务。
                if getattr(self.client, 'last_request_timeout', False):
                    result = self._timeout_result()

                if isinstance(result, dict):
                    status = result.get('status')
                    msg = result.get('msg', '未知原因')

                    if status == 'success':
                        logger.info(f"任务[{task_name}]执行完成: {msg}")
                        self.task_results[task_name] = result
                        break
                    elif status == 'timeout':
                        logger.error(f"任务[{task_name}]因接口超时终止，放弃本次执行: {msg}")
                        self.task_results[task_name] = result
                        return False
                    elif status == 'outcome_unknown':
                        logger.error(f"任务[{task_name}]结果无法确认，停止后续任务并等待人工核对: {msg}")
                        self.task_results[task_name] = result
                        return False
                    elif status == "Unauthorized":
                        logger.error(f"任务[{task_name}]因未登录强行停止所有任务: {msg}")
                        self.task_results[task_name] = result
                        return False
                    elif status == 'captcha_failed':
                        captcha_data = result.get('captcha_data', {})
                        logger.error(f"任务[{task_name}]因验证码失败: {msg}")
                        self.task_results[task_name] = {
                            'status': 'captcha_failed',
                            'msg': msg,
                            'captcha_data': captcha_data
                        }
                        break
                    elif status == 'captcha':
                        logger.warning(f"任务[{task_name}]因验证码中断: {msg}")
                        self.task_results[task_name] = result
                        break
                    elif status == 'stop':
                        logger.error(f"任务[{task_name}]主动停止: {msg}")
                        self.task_results[task_name] = result
                        break
                    else:
                        if attempt < self.retry_attempts:
                            logger.warning(f"任务[{task_name}]第{attempt}次执行失败({msg})，正在重试...")
                            time.sleep(random.uniform(1, 2))
                        else:
                            logger.error(f"任务[{task_name}]执行失败，已达到最大重试次数")
                            self.task_results[task_name] = result
                else:
                    logger.error(f"任务[{task_name}]返回格式错误")
                    self.task_results[task_name] = {
                        'status': 'failed',
                        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'msg': f'任务[{task_name}]返回格式错误',
                    }
                    break

            except Exception as e:
                if getattr(self.client, 'last_request_timeout', False):
                    logger.error(f"任务[{task_name}]因接口超时终止，放弃本次执行: {e}")
                    self.task_results[task_name] = self._timeout_result()
                    return False
                if attempt < self.retry_attempts:
                    logger.warning(f"任务[{task_name}]第{attempt}次执行异常: {e}，正在重试...")
                    time.sleep(random.uniform(1, 2))
                else:
                    logger.error(f"任务[{task_name}]执行异常: {e}")
                    self.task_results[task_name] = {
                        'status': 'error',
                        'error': str(e),
                        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S')
                    }
        return True

    def _timeout_result(self) -> dict:
        """构造统一的接口超时结果"""
        url = getattr(self.client, 'last_timeout_url', '')
        msg = '接口请求超时，已放弃本次执行'
        if url:
            msg += f'（{url}）'
        return {
            'status': 'timeout',
            'msg': msg,
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S')
        }

    def process_all_tasks(self, *, day: date | None = None, ban_id: int = 0) -> dict:
        """指定日期仅供离线演练使用，实际运行以进程本地日期为准。"""
        if ban_id == 1:
            logger.info("BanId=1账号仅执行签到任务")
            task_methods = (("签到任务", TASK_METHODS["签到任务"]),)
        else:
            task_methods = TASK_METHODS.items()

        sunday = (day or date.today()).weekday() == 6
        if not sunday:
            logger.info("非周日，不执行每周自动兑换章节卡任务")
        for task_name, method in task_methods:
            if task_name == "阅读时长上报" and not self.user.readtime_task_config:
                continue
            if task_name == "每周自动兑换章节卡" and not sunday:
                continue
            if not self.run_task(task_name, getattr(self.client, method)):
                break
        return self.task_results
