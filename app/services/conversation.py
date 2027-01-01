"""区分新创作、引用讨论和延续一张图。只处理本会话中已授权的上下文。"""

import re


def starts_new_task(message: str) -> bool:
    """明确重开时，优先隔离此前的画面和讨论，即使句中提到了上一张。"""
    return bool(
        re.search(
            r"全新|重新开始|从头开始|新任务|换个主题|(?:忽略|忘掉|不要参考|不用|不沿用|不要沿用)"
            r"(?:掉|再)?(?:之前|此前|前面|上面|刚才|上一张|上张)|start over|from scratch|new task",
            message,
            re.IGNORECASE,
        )
    )


def refers_to_discussion(message: str) -> bool:
    """显式引用讨论允许读取文字，不因此绑定上张图片。"""
    return bool(
        re.search(
            r"(?:上面|上文|以上|上述|前面|之前|刚才|刚刚|我们|刚聊的)(?:的|所)?"
            r"(?:讨论|聊|谈|约定|说|设计|设定|描述|要求|内容|方案|总结|对话|需求)"
            r"|(?:根据|按|按照|基于)(?:上文|以上|上述|前文)|as discussed|what we discussed",
            message,
            re.IGNORECASE,
        )
    )


def asks_about_image(message: str) -> bool:
    """仅将明确指向图像的评价或提问绑定到最近成图，避免把改图指令当作问答。"""
    if starts_new_task(message) or re.search(
        r"改成|换成|生成一|重新生成|修改|重绘|帮我画|写提示词|编辑|换掉|改为|调整为", message
    ):
        return False
    return bool(
        re.search(r"这张图|这幅画|这张画|上一张|上张图|刚生成的图|这张的|这幅图", message)
        and re.search(r"怎么样|如何|什么|哪些|评价|分析|点评|觉得|看法|好不好|吗|[?？]", message)
    )


def requests_image_change(message: str) -> bool:
    """识别省略了“上一张”的续改；普通问答和独立创作不自动附图。"""
    return bool(
        re.search(
            r"^(?:请|帮我|麻烦|能否|可以|再|就|那|把|将|给|稍微|只|一下|，|\s)*"
            r"(?:背包|背景|人物|头发|发色|衣服|服装|构图|光线|光照|姿势|镜头|画面|色调|"
            r"她|他|它|这个角色|同一角色|这个人物|原图|这张图|主体|颜色|天空)"
            r".*?(?:改成|换成|换一|改为|换为|调成|变成|调暗|调亮|改一下|调整|去掉|替换|加上)"
            r"|^(?:再把|再将|再给).+?(?:改|换|加|调|去掉)"
            r"|(?:保持|保留)(?:原来的|原有|原)?(?:构图|主体|人物|角色|姿势)不变"
            r"|还是这个角色|same character|keep the composition",
            message.strip(),
            re.IGNORECASE,
        )
    )
