"""Final synthetic test. No external PDF arguments. Score exact spans and their rendered positions."""
import re
import pymupdf as pdf
from pathlib import Path
from tools.people_eval import cases,evaluate
from tools.people_validation import old_matcher
from legalarchive.localocr import offline
from legalarchive.matching import detect
from legalarchive.people import identify


FINAL = """
原告：【江雨晨】，男，汉族。
被告：【闫立新】，女。
原告【雷敏】，住东岭县。
被告人【沈毅】，现住清江市。
申请人：【朱晓宁】。
被申请人：【陈小燕】。
上诉人：【章远航】，住本区。
被上诉人：【韩雪】。
委托人：【徐嘉诚】
委托人：【吕思琪】。
法定代表人：【蔡晓明】，经理。
法定代表人：【孔旭】，董事长。
法定代表人【马志强】，男。
代理人：【郭清】。
委托代理人：【许嘉玲】
委托诉讼代理人：【胡靖宇】，星河律师事务所律师。
代理律师：【乔文俊】。
辩护人：【石慧】，本市律师。
审判长：【尹文清】
审判员：【袁静】
审判员【孙明远】
书记员：【贾海】
书记员【叶雯】
鉴定人：【沈松涛】。
经办人：【倪佳】
联系人：【严文杰】，电话另载。
姓名：【冉雪梅】。
原告：【欧阳海峰】
被告：【司马雨辰】。
申请人：【上官清雅】
【林晓月】女士已到庭。
【张宁】先生签收材料。
【崔浩】向本院提出申请。
【贺一鸣】提交证据目录一份。
【刘书涵】于当日办理交接。
关于【郑志远】的证言，双方均无异议。
【谢平】与【袁欣】共同到场。
经审理查明，【吴晨】已付清款项。
本院通知【田敏】到庭。
原告【潘浩】诉被告【严丽】一案。
【徐博】
【钱诗涵】
【夏雨】
【傅东】
【方青】
律师执业证。
律师或承办
律师事务所
代理人可以接
委托人保密义务
律师执业证书编号
委托人或承办律师应当告知当事人。
海滨律师事务所
律师应当保守当事人秘密。
代理人执业范围
委托代理人权限
委托代理人签字
委托人应按时到场。
律师不得泄露商业秘密。
代理律师意见
原告住所地
被告主体资格
申请人请求
证人出庭费用
代理人的职责和义务
当事人均无异议。
请填写姓名和身份证号。
姓名：空白
审判员应告知回避权。
书记员核对笔录。
法定代表人变更登记
法定代表人：无
申请人：东港物业管理有限公司
原告：方圆投资股份有限公司
被告：上海林森商贸有限公司
委托人：春晓法律服务中心
陈氏律师事务所
高新区人民检察院
王家社区居民委员会
江南农村商业银行
上诉人：海星机械厂
人民法院
案件
保密
签收
证据
转交
周日
任命
金价
钱财
高空
何处
严谨
方针
陈情
江水
田园
张力
法律援助机构
本案审理终结。
"""


def build():
    doc=pdf.open()
    clean=FINAL.strip().splitlines()
    for i,line in enumerate(clean):
        if i%14==0:
            p=doc.new_page(width=595,height=800)
        p.insert_text((40,55+50*(i%14)),re.sub("[【】]","",line),fontname="china-s",fontsize=15)
    return doc


def run():
    offline()
    print("V0.2.2",evaluate(old_matcher(),FINAL))
    with build() as doc:
        dest=Path("LegalArchive-V0.2.3-demo.pdf")
        if not dest.exists():
            with dest.open("xb") as file:
                file.write(doc.tobytes(garbage=4,deflate=True))
        for mode in ("precise","recall"):
            metrics=evaluate(lambda t:[(p.start,p.end) for p in identify([t],mode)[0]],FINAL)
            predicted=set()
            for page in doc:
                for region in detect(page,[],["人名","法定代表人"],name_mode=mode):
                    x,y,u,v=region.box
                    row=page.number*14+round((v-5-55)/50)
                    predicted.add((row,round((x+2-40)/15),round((u-2-40)/15)))
            expected={(i,a,b) for i,(_,gold) in enumerate(cases(FINAL)) for a,b in gold}
            print(mode,metrics,"PDF TP/FP/FN",len(predicted&expected),
                  len(predicted-expected),len(expected-predicted))


if __name__=="__main__":
    run()
