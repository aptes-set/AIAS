"""
JS Intelligence Service

V4 Upgrade Layer

职责：

1. JS业务逻辑智能分析
2. 关键词语义提取
3. 数据流风险辅助分析
4. Crypto调用关联
5. 输出V4 SecurityEvidence兼容结构


不会替代原有JS扫描器。
作为AI研判增强层存在。
"""


from __future__ import annotations


import re
import hashlib
from typing import Any


from app.services.evidence_adapter import (
    SecurityEvidence,
    PluginContext,
    AssetContext,
)



# =====================================================
# JS关键词模型
# =====================================================


KEYWORD_RULES = {


    "credential":

        [

            r"token",

            r"jwt",

            r"authorization",

            r"bearer",

            r"session",

            r"cookie"

        ],



    "api_resource":

        [

            r"/api/",

            r"/user",

            r"/admin",

            r"/account",

            r"/profile"

        ],



    "crypto":

        [

            r"CryptoJS",

            r"WebCrypto",

            r"AES",

            r"RSA",

            r"encrypt",

            r"decrypt"

        ],



    "internal":

        [

            r"127\.0\.0\.1",

            r"localhost",

            r"internal",

            r"metadata"

        ]

}




# =====================================================
# JS Intelligence Engine
# =====================================================


class JSIntelligenceEngine:



    def __init__(self):

        pass



    # -------------------------------------------------
    # hash
    # -------------------------------------------------

    def _hash(
            self,
            text:str
    ) -> str:


        return hashlib.sha256(

            text.encode(
                errors="ignore"
            )

        ).hexdigest()[:32]



    # -------------------------------------------------
    # keyword extraction
    # -------------------------------------------------

    def extract_keywords(
            self,
            content:str
    )->dict[str,list[str]]:


        result = {}


        for category,rules in KEYWORD_RULES.items():

            hits=[]


            for rule in rules:


                if re.search(
                        rule,
                        content,
                        re.I
                ):

                    hits.append(rule)



            if hits:

                result[category]=hits



        return result



    # -------------------------------------------------
    # developer pattern analysis
    # -------------------------------------------------

    def analyze_pattern(
            self,
            content:str
    )->dict[str,Any]:


        keywords = self.extract_keywords(
            content
        )


        risks=[]



        if "credential" in keywords:


            risks.append(

                {

                    "type":
                        "credential_exposure",


                    "reason":
                        "发现认证相关数据处理逻辑"

                }

            )



        if "crypto" in keywords:


            risks.append(

                {

                    "type":
                        "crypto_usage",


                    "reason":
                        "发现客户端密码学调用"

                }

            )



        if "api_resource" in keywords:


            risks.append(

                {

                    "type":
                        "api_logic_exposure",


                    "reason":
                        "发现业务接口调用"

                }

            )



        return {


            "keywords":
                keywords,


            "risks":
                risks

        }



    # -------------------------------------------------
    # generate evidence
    # -------------------------------------------------

    def analyze(
            self,
            js_code:str,
            asset:str|None=None
    )->list[SecurityEvidence]:


        result = self.analyze_pattern(
            js_code
        )


        evidences=[]



        for risk in result["risks"]:


            evidence = SecurityEvidence(


                evidence_id=
                    "js_" +
                    self._hash(
                        js_code +
                        risk["type"]
                    ),



                source=

                    PluginContext(

                        name=
                            "js_intelligence",

                        version=
                            "4.0"

                    ),



                evidence_type=

                    risk["type"],



                vuln_type=

                    risk["type"],



                confidence=
                    0.65,



                title=

                    risk["reason"],



                asset=

                    AssetContext(

                        host=
                            asset

                    )
                    if asset

                    else None,



                raw_data={


                    "keywords":
                        result["keywords"],


                    "source":
                        "js_analysis"

                }

            )


            evidences.append(
                evidence
            )



        return evidences





# =====================================================
# singleton
# =====================================================


js_intelligence = JSIntelligenceEngine()




# =====================================================
# router helper
# =====================================================


async def analyze_js_intelligence(
        js_code:str,
        asset:str|None=None
):


    return js_intelligence.analyze(

        js_code,

        asset

    )