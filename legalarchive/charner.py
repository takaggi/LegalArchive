"""Local BIO sequence labeller for short name fields in simplified Chinese documents."""
from pathlib import Path
import re
from functools import lru_cache

MODEL = Path(__file__).with_name("civil_names.crfsuite")
FAMILY = frozenset(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦许何吕张孔曹严华金魏陶姜谢邹苏潘范彭鲁韦马方任袁鲍唐费岑薛雷贺倪汤滕罗毕郝安常傅皮齐康伍余元顾孟黄萧尹姚邵汪毛戴宋庞熊纪舒董梁杜闵季贾江郭林钟徐高夏蔡田胡刘丁邓曾肖程冉陆叶廖阮段白侯龙赖谭石崔莫易武向温邱洪兰柳颜柯霍骆孔包祝黎乔史卓闫宁苗樊邬俞任钟方殷盛焦单龚凌童费涂岳于彭段万路庄席邢葛卞滕熊边萧欧雷贺庞易卢章韦隋邓毕顾隗柏窦尤陶康隋沈华袁康孟石戴姚段夏余蓝曾司欧诸冷苏翟廖蒋解关古姬龙牛代付叶强文常傅左辛任练向全尚尹许丁马"
)
DOUBLE = ("欧阳","司马","诸葛","上官","东方","南宫","夏侯","公孙","慕容","端木","令狐","皇甫","长孙")
GIVEN = "伟芳娜敏静丽强磊军洋勇艳杰娟涛明超秀霞平刚桂英峰华建国玲宇浩凯雨宁诗佳怡洁辰晨然悦琳一可馨斌飞鹏雪雅航轩博杰文卓成清妍林阳海辉松远安诚振东亮梅涛嘉琪慧欣兰川月云宁恒桐岩帆思维志航俊健秋春晓红梅浩宏子天旭青青珊婷颖莉辉玉薇琪睿涵怡泽新诚宁楠倩磊琪春和宇媛峰皓辉轩越宁萍东婉静靖宸柔星小晗彤鹏熙扬凡欣洪哲秀彬琳翔乐允霖书丽宇南雪昕鸿方新立丹明清光武江夏海晓龙涛林心楠彦美晨涵文平磊杰奇斌秋毅桐嘉志峰成龙智超冰杨君晓月思齐"
TITLE = re.compile(r"(?:法定代表人|诉讼代表人|代理人|法人代表|委托人|原告|被告人?|申请人|上诉人|证人|审判员|书记员|审判长|经办人|联系人|姓名|当事人|收款人|辩护人|鉴定人|承办律师|代理律师|负责人|受托人|签收人):?")
BOUNDARY = re.compile(r"[,。;:()、]|先生|女士|律师|向|与|诉|系|于|已|提交|出庭|签署|签收|担任|主张|支付|到庭|陈述|提出|应|签字|记录|参加|称|表示|代理")


def features(text):
    ends = {m.end() for m in TITLE.finditer(text)}
    bounds = {m.start() for m in BOUNDARY.finditer(text)}
    bounds.add(len(text))
    chars = []
    for i,ch in enumerate(text):
        flags = (str(int(ch in FAMILY))+str(int(ch in GIVEN)))
        chars.append([ch,"group"+flags,"shape"+("digit" if ch.isdigit() else "cn" if "\u3400"<=ch<="\u9fff" else "p")])
        if ch in FAMILY:
            chars[-1].append("surname")
        if ch in GIVEN:
            chars[-1].append("given")
        if text[i:i+2] in DOUBLE:
            chars[-1].append("compound")
    result=[]
    for i in range(len(text)):
        f=["bias"]
        for j in range(max(i-2,0),min(i+3,len(text))):
            f.extend(str(j-i)+":"+word for word in chars[j])
        if i==0:
            f.append("first")
        if i and text[i-1] in ",、:。;":
            f.append("afterSep")
        for k in range(5):
            if i-k in ends:
                f.append("afterTitle"+str(k))
            if i+k+1 in bounds:
                f.append("untilBoundary"+str(k))
        if i in ends and text[i] in FAMILY:
            f.append("fieldStart")
        result.append(f)
    return result


@lru_cache(maxsize=1)
def _tagger():
    import pycrfsuite
    model=pycrfsuite.Tagger()
    model.open(str(MODEL))
    return model


def spans(text):
    tagger=_tagger()
    tags=tagger.tag(features(text))
    for i,tag in enumerate(tags):
        if tag!="B":
            continue
        j=i+1
        while j<len(tags) and tags[j]=="I":
            j+=1
        if j-i>=2:
            yield i,j,min(tagger.marginal(tags[k],k) for k in range(i,j))
