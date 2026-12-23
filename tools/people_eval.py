"""Synthetic Chinese legal examples. Report only span counts and scores."""
import re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from legalarchive.matching import normalize

# Brackets mark exact person boundaries; no names are copied from external documents.
SAMPLES = """
原告：【陈雨桐】，女，住本市。
被告【张平】，男，汉族。
法定代表人：【邱明远】，经理。
委托人：【周海宁】
代理人：【蒋佳琪】，律师。
审判员【何立】
书记员：【叶秋】
审判长：【梁华清】
委托诉讼代理人：【罗晓枫】，海港律师事务所律师。
经办人：【曹景川】
申请人：【陶小满】，住上海市。
被申请人：【冯皓】。
上诉人【唐慧】向本院提出上诉。
被上诉人：【郑海洋】
被告人：【洪晓晴】，无业。
证人【王江】出庭作证。
诉讼代表人：【吕岩】
承办律师：【吴舒云】
联系人：【孙文清】，电话另附。
姓名：【徐静】
原告：【欧阳清和】，男。
证人：【司马若兰】。
申请人：【肖雨】
委托人【彭云】已签收文件。
鉴定人：【钱林峰】
书记员【严宁】记录在案。
代理律师【卫敏】出席庭审。
【刘斌】向【秦晓敏】支付货款。
本院认为，【高云峰】应承担赔偿责任。
经查，【朱琳】于本月离开住所。
【林森】与【胡雪】共同签署合同。
原告【赵欣】诉被告【黄博】买卖合同纠纷一案。
【马晓峰】先生已收到通知。
当事人：【宋婉清】、【柳青】
【白秋月】女士于次日签收。
【苏晨】
【方圆】
【夏安】
【段子轩】
【江文】
【金星】
王律师提交了书面说明。
律师执业证。
律师或承办，
律师事务所。
代理人可以接
委托人保密义务。
执业证
或承办
事务所
可以接
保密义务
律师执业证号应准确填写。
委托人可以接受约定的方案。
代理人或承办律师应当签字。
律师应当履行保密义务。
律师事务所对案件进行归档。
代理人依法履职。
申请人自行承担。
委托人签字：
法定代表人身份证明书
法定代表人授权委托书
被告住所地为合同履行地。
原告提交证据。
证人证言
审判员应当回避。
书记员应如实记录。
姓名：未填写
姓名：自然人
经办人签章
联系人电话：
被告：上海清禾科技有限公司。
原告：北京星云律师事务所。
申请人：东海市人民法院。
委托人：华川投资有限责任公司。
代理人：西岭法律服务中心。
上诉人：南山支行
广州南风律师事务所
王家村村民委员会
联系电话
合同
马路
高院
方可
张贴
李子
林地
江南
陈述
金钱
周末
田地
胡同
何时
吴江区人民法院
签名或盖章
原告与被告均未提出异议。
本院依法组成合议庭。
保密条款及违约责任
"""


def cases(samples=SAMPLES):
    for s in samples.strip().splitlines():
        line = ""
        expected = set()
        for i, chunk in enumerate(re.split("[【】]",s)):
            start = len(line)
            line += normalize(chunk)
            if i%2:
                expected.add((start,len(line)))
        yield line,expected


def evaluate(predict,samples=SAMPLES):
    tp=fp=fn=0
    errors=[]
    for i,(line,expected) in enumerate(cases(samples)):
        hits = set(predict(line))
        tp+=len(hits&expected)
        fp+=len(hits-expected)
        fn+=len(expected-hits)
        if hits!=expected:
            errors.append(i)
    p=tp/max(1,tp+fp)
    r=tp/max(1,tp+fn)
    return dict(lines=i+1,tp=tp,fp=fp,fn=fn,precision=round(p,4),recall=round(r,4),
                f1=round(2*p*r/max(p+r,1e-9),4),error_indices=errors)


if __name__=="__main__":
    from legalarchive.localocr import offline
    offline()
    from legalarchive.people import identify
    for mode in ("precise","recall"):
        print(mode,evaluate(lambda s:((p.start,p.end) for p in identify([s],mode)[0])))
