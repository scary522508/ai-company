"""Reviewer 节点 - 人工审核（中断点）"""
from app.core.state import CompanyState


async def reviewer_node(state: CompanyState) -> CompanyState:
    """
    检查审核状态。如果已审核通过则继续，否则标记等待审核。
    在实际实现中，这个节点会触发 interrupt() 暂停图执行。
    在自定义编排中，我们通过状态来控制流程。
    """
    if state.get("review_approved"):
        state["stage"] = "approved"
        state["updated_at"] = __import__("datetime").datetime.now().isoformat()
        return state

    # 未审核，标记为等待审核
    state["stage"] = "awaiting_review"
    state["updated_at"] = __import__("datetime").datetime.now().isoformat()
    return state
