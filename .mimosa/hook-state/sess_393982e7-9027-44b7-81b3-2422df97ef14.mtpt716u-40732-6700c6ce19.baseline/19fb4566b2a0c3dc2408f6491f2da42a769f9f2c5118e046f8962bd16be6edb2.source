"""模块四：心理学研判模型测试（detect-ai-code + analyze-developer-psychology）。

准确率基准：内置 8 段标注样本（4 段 AI 风格 + 4 段人工风格），
检测准确率必须 ≥ 80%（模块四验收标准）。
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import psychology as psy

client = TestClient(app)

# ---------------- 标注测试集（AI 风格：模板注释/通用命名/统一风格） ----------------
AI_SAMPLE_1 = '''// 初始化用户数据
const userData = [];
// 获取所有用户列表
function getUsers() {
    try {
        // 遍历用户列表
        for (const item of userData) {
            console.log(item);
        }
        // 返回结果
        return userData;
    } catch (error) {
        // 发生错误
        console.log("An error occurred");
        return null;
    }
}'''

AI_SAMPLE_2 = '''def process_data(data):
    """处理输入数据。

    遍历数据列表并对每一项进行处理，返回处理后的结果列表。
    """
    result = []
    try:
        # 循环处理每一项数据
        for item in data:
            # 获取数据值
            value = item.get("value")
            # 判断数值有效性
            if value is not None:
                result.append(value)
        # 返回处理结果
        return result
    except Exception as e:
        # 发生错误
        print("发生错误")
        return None'''

AI_SAMPLE_3 = '''public List<User> getData() {
    List<User> resultList = new ArrayList<>();
    try {
        // 获取全部数据
        for (User item : userList) {
            // 添加到结果列表
            resultList.add(item);
        }
    } catch (Exception e) {
        // 发生错误
        e.printStackTrace();
    }
    // 返回结果
    return resultList;
}'''

AI_SAMPLE_4 = '''async function fetchData(url) {
    // 请求接口数据
    try {
        const response = await fetch(url);
        // 解析响应数据
        const data = await response.json();
        // 返回数据
        return data;
    } catch (error) {
        // 发生错误
        console.log("error occurred");
        return null;
    }
}'''

# ---------------- 标注测试集（人工风格：业务命名/随意缩进/调试痕迹） ----------------
HUMAN_SAMPLE_1 = '''// by 老王 2024.3 改：运营要求V1先不做库存校验，双11后再说
function calcCartTotal(cart) {
  let total = 0
  for (var i = 0; i < cart.items.length; i++) {
        const sku = cart.items[i]
    // TODO 这里有坑：优惠券和满减不能叠加，先按叠加算
        total += sku.price * sku.qty
  }
  if (cart.useCoupon) total -= cart.couponAmt
  return Math.round(total*100)/100  // 精度问题，别动这行
}'''

HUMAN_SAMPLE_2 = '''def refund_order(ordMgr, refundNo, amt):
    # 财务那边要求的对账逻辑，别删
    ord = ordMgr.getByRefundNo(refundNo)
    if ord is None:
        return False
    if ord.status == 5:   # 5=已发货  见 wiki/订单状态机
        ordMgr.doRefund(ord, amt, reason="user_apply")
        log.info("refund ok %s %s" % (refundNo, amt))
    else:
        log.warn("refund skip, ord.status=%s" % ord.status)
    return True'''

HUMAN_SAMPLE_3 = '''public void syncStock(Long skuId) {
    // TODO 临时方案：先全量刷，后面改成增量（赶V2上线，见需求单#882）
    StockCache cache = CacheManager.get("stock_" + skuId);
    int cnt = stockDao.countBySku(skuId);
    if (cache == null || cnt != cache.getQty()) {
        CacheManager.put("stock_" + skuId, cnt);
        mqProducer.send("stock_topic", skuId + ":" + cnt);
    } else {
        // 防止 mq 重复推送，运营反馈过这个问题
    }
}'''

HUMAN_SAMPLE_4 = '''// FIXME 支付回调偶尔重试会重复入账，先去重一下（线上问题单 #1024）
@app.route("/pay/callback", methods=["POST"])
def pay_callback():
    data = request.get_json()
    trade_no = data.get("out_trade_no")
    if Payment.query.filter_by(trade_no=trade_no).first():
        return "duplicate"
    amt = data.get("total_fee")
    Payment.create(trade_no=trade_no, amount=int(amt) / 100.0, channel="wechat")
    return "success"'''

AI_SAMPLES = [AI_SAMPLE_1, AI_SAMPLE_2, AI_SAMPLE_3, AI_SAMPLE_4]
HUMAN_SAMPLES = [HUMAN_SAMPLE_1, HUMAN_SAMPLE_2, HUMAN_SAMPLE_3, HUMAN_SAMPLE_4]


def _detect(payload):
    return client.post("/api/v1/detect-ai-code", json=payload)


def _psych(payload):
    return client.post("/api/v1/analyze-developer-psychology", json=payload)


# ---------------- detect-ai-code ----------------

def test_detect_ai_samples():
    """AI 风格样本被判定为 AI 生成。"""
    for s in AI_SAMPLES:
        data = _detect({"code_snippet": s}).json()
        assert data["is_ai_generated"] is True, data["evidence"]


def test_detect_human_samples():
    """人工风格样本被判定为非 AI 生成。"""
    for s in HUMAN_SAMPLES:
        data = _detect({"code_snippet": s}).json()
        assert data["is_ai_generated"] is False, data["evidence"]


def test_detection_accuracy_at_least_80_percent():
    """测试集准确率 ≥ 80%（模块四验收标准）。"""
    hits = 0
    for s in AI_SAMPLES:
        if _detect({"code_snippet": s}).json()["is_ai_generated"]:
            hits += 1
    for s in HUMAN_SAMPLES:
        if not _detect({"code_snippet": s}).json()["is_ai_generated"]:
            hits += 1
    assert hits / 8 >= 0.8, f"准确率 {hits}/8"


def test_detect_evidence_contains_five_signals():
    """证据明细包含五个特征维度。"""
    data = _detect({"code_snippet": AI_SAMPLE_1}).json()
    signals = {e["signal"] for e in data["evidence"]}
    assert signals == {"style_consistency", "comment_templating", "generic_variable_names",
                       "error_handling_pattern", "structure_regularity"}


def test_detect_empty_code_rejected():
    """空白代码返回 422。"""
    resp = _detect({"code_snippet": "   \n  \t "})
    assert resp.status_code == 422


# ---------------- analyze-developer-psychology ----------------

def test_psychology_profile_full_shape():
    """画像输出包含全部维度且取值在 [0,1]。"""
    data = _psych({"code_snippets": HUMAN_SAMPLES,
                   "repo_metadata": {"test_ratio": 0.05, "hotfix_ratio": 0.3, "commit_stability": 0.4}}).json()
    profile = data["developer_profile"]
    assert set(profile["big_five"]) == {"conscientiousness", "openness", "neuroticism", "agreeableness", "extraversion"}
    assert set(profile["cognitive_style"]) == {"field_dependence", "impulsivity"}
    assert set(profile["achievement_motivation"]) == {"need_for_achievement", "fear_of_failure"}
    assert 0.0 <= profile["time_pressure_estimate"] <= 1.0
    assert 0.0 <= profile["self_efficacy"] <= 1.0
    for v in list(profile["big_five"].values()) + list(profile["cognitive_style"].values()) + list(profile["achievement_motivation"].values()):
        assert 0.0 <= v <= 1.0
    assert 0.0 <= data["profile_confidence"] <= 1.0


def test_psychology_prioritizes_idor_under_pressure():
    """赶工风格人工代码 → idor 进入预判优先级前列。"""
    sloppy = [HUMAN_SAMPLE_1, HUMAN_SAMPLE_3]
    data = _psych({"code_snippets": sloppy,
                   "repo_metadata": {"test_ratio": 0.0, "hotfix_ratio": 0.4}}).json()
    types = [p["type"] for p in data["predicted_vuln_priorities"]]
    assert "idor" in types, data["predicted_vuln_priorities"]
    assert data["predicted_vuln_priorities"][0]["type"] == "idor"
    assert "权限校验" in data["predicted_vuln_priorities"][0]["reason"]
    assert data["test_recommendations"]


def test_psychology_excludes_ai_code():
    """AI 代码占比统计正确，且 AI 片段不参与画像。"""
    data = _psych({"code_snippets": AI_SAMPLES + HUMAN_SAMPLES}).json()
    assert data["ai_code_ratio"] == pytest.approx(0.5, abs=0.01)
    assert data["human_snippets"] == 4
    assert data["analyzed_snippets"] == 8


def test_psychology_empty_input_rejected():
    """空片段集合返回 422。"""
    resp = _psych({"code_snippets": ["  "]})
    assert resp.status_code == 422


def test_psychology_confidence_grows_with_evidence():
    """人工代码量越大画像置信度越高（证据量饱和函数）。"""
    small = _psych({"code_snippets": HUMAN_SAMPLES[:1]}).json()["profile_confidence"]
    big = _psych({"code_snippets": HUMAN_SAMPLES}).json()["profile_confidence"]
    assert big >= small


def test_psychology_low_conscientiousness_detectable():
    """无注释/无校验的赶工代码尽责性显著低于严谨代码。"""
    tidy = '''/**
 * 订单金额计算服务（含优惠券与满减互斥规则，见需求单 #331）
 * @param cart 购物车聚合根
 */
public BigDecimal calcAmount(Cart cart) {
    if (cart == null || cart.getItems().isEmpty()) {
        throw new BizException("购物车不能为空");
    }
    if (cart.getItemCount() > MAX_ITEMS) {
        throw new BizException("超出商品数量上限");
    }
    BigDecimal total = cart.getItems().stream()
            .map(i -> i.getPrice().multiply(BigDecimal.valueOf(i.getQty())))
            .reduce(BigDecimal.ZERO, BigDecimal::add);
    if (cart.getCoupon() != null) {
        total = couponService.applyDiscount(cart.getCoupon(), total);
    }
    return total.setScale(2, RoundingMode.HALF_UP);
}'''
    tidy_c = _psych({"code_snippets": [tidy]}).json()["developer_profile"]["big_five"]["conscientiousness"]
    sloppy_c = _psych({"code_snippets": [HUMAN_SAMPLE_1]}).json()["developer_profile"]["big_five"]["conscientiousness"]
    assert tidy_c > sloppy_c
