"""Separate synthetic validation corpus. Markers are not visible to either engine."""
import ast
import subprocess
from tools.people_eval import evaluate, cases
import re

HELD_OUT = """
原告：【陈嘉树】，住所另载。
被告：【薛芸】，汉族。
被告人【孟航】到庭。
上诉人：【卢泽宇】。
被上诉人：【顾清扬】，现居海州市。
法定代表人：【韩秋玲】，职务为总经理。
委托人：【冯瑞】。
法定代表人【袁文博】，董事长。
委托代理人：【唐思雨】。
委托诉讼代理人【罗浩】，律师。
委托诉讼代理人：【尚可欣】，某律师事务所律师。
审判长【顾泽】
审判员：【叶雨婷】
书记员：【葛依宁】
书记员【季晗】。
经办人：【谢睿】
经办人：【姜宇航】，电话详见附页。
姓名：【梁思远】
姓名：【董宁】
证人：【雷云飞】。
证人【侯丹】出庭。
申请人：【司马文卓】。
申请人【严浩然】提交材料。
被申请人：【孙凯】，男。
代理人：【陈璐】，女。
委托人：【徐浩天】。
代理律师：【潘雪】
鉴定人：【高俊杰】。
原告【陶冉】与被告【赵晨】均到庭。
【欧阳若雪】于昨日收到副本。
【许文彬】向法院提交书证。
请【宋志远】于十日内返还原物。
【胡晨曦】已经收到款项。
本院询问了【钱宇】。
经审查，【易海峰】应承担责任。
【邵林】先生系借款人。
【萧宁】女士签收回执。
【沈乐】与【郑岚】共同出资。
【石天佑】
【何雨】
【安平】
【姚晨光】
【周月】
【杜文轩】
律师执业证
代理人或承办
律师事务所；
委托人可以接
代理人保密义务
承办律师执业证号：
本律师事务所接受委托。
法定代表人资格证明
委托人应提供必要资料。
委托代理人不得超越权限。
代理人可以接受委托。
律师或者其他法律工作者
执业证复印件
承办律师应尽职责。
代理人签字
委托人签章
原告的举证责任
被告未到庭。
证人应当如实陈述。
审判员应遵守纪律。
书记员负责记录。
双方当事人同意调解。
姓名：待补充
委托人：某公司
法定代表人：未登记
申请人：东湖建筑有限公司
被告：陈氏设备制造有限责任公司。
姓名和身份信息不得泄露。
被申请人：西城人民法院。
被告：青松村民委员会
委托人：南湖街道办事处
原告：星海融资担保有限公司
代理人：远航法律服务中心
申请人：锦江商业银行
被告：王家镇卫生院
王某律师事务所
重庆市公证处
公司
王朝
高层
方能
任职
朱砂
陈列
唐代
周转
李树
吴地
金属
钱款
合同编号
承办单位
保密责任
申请人代理权限
委托事项
律师证明
"""


def old_matcher():
    import pathlib
    source=subprocess.check_output(["git","show","177b6f0:legalarchive/matching.py"],
                         cwd=pathlib.Path(__file__).resolve().parents[1]).decode("utf8")
    rules=next(ast.literal_eval(node.value) for node in ast.parse(source).body
               if isinstance(node,ast.Assign) and getattr(node.targets[0],"id",None)=="RULES")
    return lambda t: [m.span("value") for key in ("人名","法定代表人") for m in re.finditer(rules[key],t)]


if __name__=="__main__":
    from legalarchive.localocr import offline
    offline()
    from legalarchive.people import identify
    from tools.people_eval import SAMPLES
    for group,samples in (("development",SAMPLES),("validation",HELD_OUT)):
        print(group,"baseline",evaluate(old_matcher(),samples))
        for mode in ("precise","recall"):
            print(group,mode,evaluate(lambda t:[(p.start,p.end) for p in identify([t],mode)[0]],samples))
