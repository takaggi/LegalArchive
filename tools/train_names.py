"""Offline training. Contains no PDF reader, external corpora or evaluation imports."""
import random
from pathlib import Path
import sys
import pycrfsuite

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from legalarchive.charner import GIVEN, FAMILY, DOUBLE, MODEL, features

rng=random.Random(23750)
pick=rng.choice
ROLES="原告 被告 申请人 被申请人 上诉人 法定代表人 代理人 委托诉讼代理人 审判员 书记员 审判长 证人 代理律师 鉴定人 委托人 收款人 负责人 辩护人 姓名 受托人 联系人 经办人 当事人".split()


def person():
    # Include uncommon characters without depending on a closed given-name vocabulary.
    return pick(DOUBLE if rng.random()<.09 else sorted(FAMILY))+''.join(
        chr(rng.randrange(0x4e00,0x9600)) if rng.random()<.23 else pick(GIVEN)
        for _ in range(pick([1,2,2])))


def examples():
    for _ in range(3200):
        role=pick(ROLES)+pick(["",":",":"])
        name=person()
        suffix=pick(["","。",",男。",",女。","先生","女士","出庭。","系本案当事人。","向法院提出申请。","已支付全部款项。","于昨日签字。","提交书面答复。",",住本地。","律师","到庭陈述。"])
        prefix=pick([role,role,role,"","经调查,","本院认为,","本案中,","昨日,"]) if suffix else role
        line=prefix+name+suffix
        labels="O"*len(prefix)+"B"+"I"*(len(name)-1)+"O"*len(suffix)
        if rng.random()<.27:
            other=person()
            link=pick(["诉被告","、","与","与被告","向","及"])
            line=role+name+link+other+"参加了庭审。"
            labels="O"*len(role)+"B"+"I"*(len(name)-1)+"O"*len(link)+"B"+"I"*(len(other)-1)+"O"*6
        yield line,labels
        if rng.random()<.25:
            head=pick(["请","本院询问","由","经审理,","本院通知","现由","委托",""])
            tail=pick(["签收。","参加诉讼。","。","到庭。","先生","女士","履行。","签字。"])
            yield head+name+tail, "O"*len(head)+"B"+"I"*(len(name)-1)+"O"*len(tail)
        # Negative contexts: organisations, procedural clauses, forms and ordinary prose.
        suffix=pick(["服务站","商贸集团","实业有限公司","投资公司","信用合作联社","律师事务所","人民检察院","管理委员会","营业部","银行","村委会","中级人民法院","街道办事处"])
        stem=pick(["华新","安宁","京华","永安","平川","明海","东湖","南城","广源","上海","兴隆","苏州"])
        negative=pick([stem+suffix,stem+suffix+"。","没有提出异议。","应按时参加庭审。","本人到场","委托手续","变更通知","单位盖章","身份证件","承担费用","不得迟到。","签字确认","的意见","不服判决","支付义务","工作单位","联系电话","撤回申请","举证期限","代理权限","信息登记表","授权书","责任","履行职责","签字盖章","可以申请复议。","另有约定","副本","不详","已确认","无","依法办理","出具证明","须知","资格证明","出庭通知书","起诉状","请求","所在地","自行协商","提出异议","依法承担","职务"])
        line=pick([role,role,"律师","当事人","本院认为,",""])+negative
        yield line,"O"*len(line)


if __name__=="__main__":
    trainer=pycrfsuite.Trainer(verbose=False)
    for text,tags in examples():
        assert len(text)==len(tags)
        trainer.append(features(text),list(tags))
    trainer.set_params({"c1":.12,"c2":.25,"max_iterations":65,"feature.possible_transitions":True})
    trainer.train(str(MODEL))
    print(MODEL.stat().st_size)
