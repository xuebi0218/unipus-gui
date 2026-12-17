"""U校园（AI 版）全部接口地址。

平台改版只需改这一个文件。
"""

BASE_SSO = "https://sso.unipus.cn"
BASE_UAI = "https://uai.unipus.cn"
BASE_UCONTENT = "https://ucontent.unipus.cn"
BASE_UCLOUD = "https://ucloud.unipus.cn"

# 只有这些域名才允许带平台鉴权头（防止凭证泄露到第三方域）
PLATFORM_HOSTS = ("uai.unipus.cn", "ucontent.unipus.cn", "ucloud.unipus.cn")

# ---- SSO ----
SSO_PASSWORD_LOGIN = f"{BASE_SSO}/sso/0.1/sso/cip/login"
SSO_REFRESH_JWT = f"{BASE_SSO}/sso/4.0/sso/refresh_jwt"
SSO_SERVICE = "https://uai.unipus.cn"

# ---- UAI（账号 / 课程）----
USER_INFO = f"{BASE_UAI}/api/account/user/info"
HOME_COURSES = f"{BASE_UAI}/api/cmgt/course/getHomeCourseListByStudent"
BOOKSHELF = f"{BASE_UAI}/api/cmgt/course/my/bookshelf"

# ---- UCONTENT（进度 / 内容 / 提交）----
SUBMIT = f"{BASE_UCONTENT}/course/api/v3/newExploration/submit"

# ---- TLA（学习时长 / 学情统计）----
TLA_COURSE_DETAIL = f"{BASE_UCONTENT}/api/tla/courseStudy/courseDetail"
TLA_RESOURCE_LIST = f"{BASE_UCONTENT}/api/tla/courseStudy/resourceList"
TLA_ACTIVE = f"{BASE_UCONTENT}/api/tla/courseStudy/active"


def progress_url(course_id: str, open_id: str) -> str:
    """整门课程的单元进度。"""
    return f"{BASE_UCONTENT}/course/api/v2/course_progress/{course_id}/{open_id}/default"


def unit_progress_url(course_id: str, unit_id: str, open_id: str) -> str:
    """单个单元下所有 leaf 的通过状态。"""
    return (
        f"{BASE_UCONTENT}/course/api/v2/course_progress/"
        f"{course_id}/{unit_id}/{open_id}/default/"
    )


def content_url(course_id: str, group_id: str) -> str:
    """单个 leaf 的加密内容（题目 / 正文 / 视频元数据）。"""
    return f"{BASE_UCONTENT}/course/api/v3/content/{course_id}/{group_id}/default"


# 客户端标识（与网页端保持一致的固定值）
APP_ID = "39"
PLATFORM = "2"
APPID_FIELD = "undefined"
ORIGIN = BASE_UCONTENT
REFERER = f"{BASE_UCONTENT}/_explorationpc_default/pc.html"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36 Edg/151.0.0.0"
)
