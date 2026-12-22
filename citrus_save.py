"""Moves a Street Fighter 6 save from one Steam account to another.

SF6 doesn't use the lock MandarinJuice handles. Each 256 KB block of the save has its
own AES key, and that key is locked to the account's SteamID64 on one of 128 elliptic
curves built into the game. The account number also decides which curve.

So a save changes hands by unlocking those keys with the old account and locking them
again for the new one. The save data itself is left exactly as the game wrote it.
"""

import base64
import hashlib
import os
import struct

STEAMID64_BASE = 76561197960265728

_FLAG = 0x04
_HEADER = 16
_KEYS = 0x200
_DATA = 0x40000
_HASH = 0x20
_BLOCK = 0x20 + _KEYS + _DATA + _HASH
_TAIL = 0x1000
_M32 = 0xffffffff
_M64 = 0xffffffffffffffff

_RAW = base64.b85decode(
    "qbqWCtMiKDH6@}BaoUSJzwI~WcAO1%U6T3$QNYq~bT^G~6tA5DJwEhtqX|;E>X781A1B}dx--"
    "~ws)6$%7`^nEQ6kDjhPTh&i!6ZK<U!{Ez77{|e}ekJ)dt%%sCe9-aXr=3I1aeiTb>U9yzee@{0o}2U9-"
    "0?z4(&a!9FaVI(<(!WhiU_O{(oeO+`TfIr1PB8)jij&}Nxd%`j4&HUBICNe-"
    "j5<JU?zZN~$lBX2z*I*47JsAg9SAgdbyYZ~#n@<r=H9YN3;Kp;U6E~~`#oyIq7u!jKvC&E65=aFq>fWm|>yIcLt+``z2"
    "LU@(5uO1ozp`(wz^cZ>y!sA#Xqu=qI!EB{EsIQvUO0@w1-"
    "SuJRmgU$6y3T>rZ&AyUVrDI_5XLKGU1N&?v~SOEwAx0F{VZ!3lN{x<(<Z~@LNw!FxuF~Yn?}=A8{}aU-"
    "+LcmG)vh*E+5h0^FMEPAaFkbE1J1Dv5tI}##{fwH0pQ{)~vwvg~TiGT*VLo2B1GieUZoO$tG4#EM5!|K$n)C#g9St_Fq"
    "N-{b|XCB*QG~QEcqs3_SYp#(oHqOh;GWOs$Im_L5kRC+%Y6j#XGsbZ_EoEEu{VHQ4e8Gs#K-A1aNnQ@%~;I`;C-"
    "Rb_I<>8^3^_)geTvi<=8zM;Bp$dWCJdH;5*FzB_qvppqVRY&B+pUejUk7UM)pVdYYsyE}mEZ+?{n^6r%=ZVL3?4))8K~"
    "I@z_@ViZn_r~CM6QmL?}erNTKHqyh>|A&b!-"
    "slfwwdY)ZS1_x`@B#5H`P2eJoU$ESC%b8_&E#VE4snlzObrUe%0bdloXN=kLL(J}MgkcI0SuhmOY~Yo?Z3ImRKpnifxw"
    "-5=AAVo(JD_9B<ElWY15Y1P;-"
    "Ljl1`{iq3}FvMkIw=E0+9bD)%IfcOx!SFV)*~!%m%)3SAk9M1tQ3O%|ZGm&r)evX%jZ2dFmlxF}*0iYK^%xd>iI_kDy="
    "&nB|00eTIo!SwYGOr-8gkwSR7{XFY2yO`Ag=GT%+-sOUKzC`<ip%d?wH4jKOv;6-"
    "k>M|;mY=jnUw$pRf+2RToZ9iq|__u93cY&n05#N#d9M&D*WgNpV@XtM)6%Sz)*CMJEe^ZUXL#Tr;VnQjm}wR?FN@J#%8"
    "(ADrpM4WzKP+2ZAO5UI9*8F~Dp@5|xE4ud72Pc!MgmEdCcaW04;KBG=%5x!)lj2baTIG)WcvmNAeuu2Hh5TZ07v#XM7W"
    "IJ1vbe#IW_f7?W=U9yP%TZq?V6b%Cag+g(ku@T4VA<ReG1UX!MANEUZnr8l9W)kTDsz=gX-=7mNoER-"
    "S`7PRM&q0S%Rx@vvfQ**_uAHTNJ1#@+hb(jpq=Hc_&YAR$U?&$!d97;zndj~7Y%Vpk%H?#+>^-"
    "q}?^?dq+5rUcFatpVEWsWXlq~pyJYifb{Zc#59~<mln8`6N)ih)PEds-SL1D0f#kO=nIxiCFzi!ETH}<0bfdr%g<k_PB"
    "0ZUZC{=w(%ahJCJEN3o0z*YYUu~Rqza=>8HBXAF^-cJC-?et?FSWLxQ_|>^q@D-"
    "N;nd@MMd#Hqwu9i499oq1RvU6+yZp9tez&Hy4WMH?l@8aJA&7Z7%rr6NP@dfsUAeh}*9A7E`gN(XpWoe%wQuw_P3UGF#"
    "zQxsLH5h;bC%Qub35@KmqwhU-"
    "6C#_Tw%vK(80h`*TD8%CDkeMt*{b%wEQGC6#Nj&ONNhK5fa23m$YpL0g|`|2ZdtcNkmBymoiaYIRAewipMv1)HxPyW#`"
    "Y%wy*%{T`kSFL81}&K%}4CqUOLlh*==Oe&=)=cP2ukyqwRLmj>2U?sYAY=>!{6!*QpU?93hMV838z8sa960#kzc6UjVY"
    "zfI2EYYsWt5Fz$x{RVQiG37=)EyOn;fE!-e>Z(29aODwzb_ryW~q#othaC(lzkZ-"
    "=~nQ_?Q_*=s*1yxSmiK<@!j>3%nIYzbn36WC=)2R1UJ8ql-rUO_%*!2hi4*@rCQW>@?UR0w1gj<JeR*-"
    "^+DI!?L<mLbXexpx@$NX$%BC*W_@nA7QFnVt+D%``U(ii{$0XQq~w*;P&qCkq>`RQm<nn@>j8+$;p%US>c&M9%kc$=eR"
    "9wOv~)^jp)zG}B5!Saa&>68Efy=zhnL&~v03$5)W$|0Qenz(nx`4{(4&wl^_M=F_a#JPP@q*HkeiD4f-"
    "uhwRjzw$lqZ~xu^o~mX->`#IJ%ewr>#v3B|vhVKJ*(w{<USmoCB>6&7=Y&;icZ3+UGO${y>y>|RsY8;-"
    "qF(|4x9ATkoT>)QZb)c*IY^(VT?yKZo`^#<aT<C6ShaMWb0kqGE&UBFP_yh(B;v4!9q{LH{(Lk52Mc~|yha?MDp~sa8_"
    "c+qcv0O4BRV6MD;+%mboBri=B*d0v4w%DxmY2GvULw0Znx^2&io1hxEZLxY=67GTl8TV5@YDMYFsR#ywDkeg}^re^p7b"
    "NH=1c(JrmO6rqze+&!1`}2C$^3MT;N+lRLCyZu?HYN4t&3%g1s^LzHye<VWmv|LZpZ(Xhcin7>9Du6{RmWF@waYQ?;J7"
    "|fJpWdlF}b^Hs{#YP>L1U#7>uXg<r34pSGrjc*mBN`U~zZs)iOg|Fu?YWQVi6dadzHvKnw<XHrCE+Ik_q5y~M8<0}=lF"
    "Os1y7i^6*q+jk!pJ^D_b7`{0~_(u$XOW!kVPl6io^nw-"
    "!Dnml()ZYh?}qArog_@ehp~&~%14(4`PaM?rchK=~@bUj8)zOOkuNMgLFf`?J(e_|8r%{^|MlvwP8qSn?JC;SC$UuW8E"
    "7=aUKKP|$4F6Vo$0(^R~*9N8@Ziq-1e!4Y<@3qj4gLz70wBPnc9b1f8Q7H13q=4eh7BV`p)Q#MQj4khx&?fgpG(-"
    "yWn)bbht@56k<luSx2T>?kVZCXu2ENfBlsl@n4CkyQWnDYgmO9yjta`$Nm)j;-HZ(Y<)R3SL{8iTn2WCip#-"
    "5=Ut^X15JfhaB|lVL|eV7~0sTE|8JKoKG%QB}-"
    "wm^E0_=V^{G4(6WYWo)|<o>)2nrQ(=B!<o}fB!pcblx~w${+%U#I}J?@)H_cA@t&%e<tg=vF`$-"
    "0%p&yC!(xyLp*T7+lWkT2R&7y&JyRJ01~#<&PpFwG*H_e_ZM)TysW~11hSsf39PC?%di{K)0o?F_$;9n@+h@*+UfWIp?"
    "gQZ1I9A2tPUHq1xOcN<2})QcQ4sbr|Liyb0ypqZ%acYO>}ChCCRZTg{x5qbI8)Tqm~2%54eaR(UaCxXBk+l(qJz`E&!p"
    "8OlW>>fgLu9GMgTFzTnw&8^!>s_V$tD)*HM+uzK1jvA_px1uS~yPm&Ig%{FQ3NFNITq`D!CMXJ7vj!G|yakLwB<GxZf2"
    "9Uwe=cAIs3)u&IwLl%w>xB;I4b14#-%egeC0H}K?T@i>7Ti!-"
    "3+5B?f{p0`u?`|`^dEhC&vKK7d42E?Rg5aWLlCW#QKqGJfTplbVweQqiCkIlXFweb;)%;mQa*|IT`~64&{!9q>nDuPFL"
    "sAG{heBll_)@;fDC*nV14}&sEK_ciwv_Th%n}V)>08(=med=HUvc2y#1&2eJ*uN2l!olC916o_xw8=mC2I>_YWrcDd|Y"
    "Y(wfa^c`ODW+(8M3>2#M+JQq!%XU-"
    "(gY4?DF0!eyz(F4h!^lZC_=Gad{85mqe^w)|49P==uZ@EoW_J?<H)>cmmF7qc}lCj5JproFK1aR@8`C%b~Z4(uTjF%s-"
    "N!1loryJ^6Z_SbYCTAP>vMBW1re$o}fUWch(ZypazGA3y_6kQijC_!@oC$>le<=`||a8Eq=DM2qZJy1V2{eV1{Q?<kZ2"
    "P=Hd+w=RpZKpR_Dq`Cf-"
    "M3tim>?!O%v8Dn9x|%)$%^3|%eT7FZlj$;jiTsD=_b%UB%3M#Eq+Wg*0_v`CkT%kEfP`SOe6VhS=s8+aLYLWJCTIkgo<"
    "XP>Ghc4+7pQfQZ7!nR8AO@9p_g7@l(etnMI1YZh+jaq#RPK9y3thut%}XERXO2N=JHEKwMx9ejD&D$0+#6Dp0UOqqkh="
    "<qIkRE0XK9Jz+a-"
    "CfB)?7{jsug>;6R)7s64bn;mMuIJ0&^a2jOjmoMbVR)H2Bm2=;raASDHtn+jIPiK_Q+VFm<Z6H+Z<dh#2&1F*B_WUu{>"
    "owiDT21B$%G*%mLKtAlEjm=M2vo*sbj)*Y`q%*?^NJvia6p#g&<QoR%Gz7h_Z_zlMlaLa<mQr*?Z;FZ#GX>IWFWiy%#_"
    "ahg)D00InooaT*E$Yhu!TRuLcZGShN*!@p~sNy^w;3d<yIBSHrNQwf{&<QQiW<j=4E^pl(Z;!kRe?URCn1`YxM3knIoF"
    "8&dNef@kX2ZX%Jm}0PUv*|tPEynHub+2;2F_Q|+`FEM5M~_#4tqkKzj6s*0mEctXy%3_#0mze-"
    "a@fIWYBKl{pLU9Aw5VP40=20ChMkM3tgHQwT;O4zL4yC4x>i9($VnpqVK8g}V;d8Acla?+;Y}(}`X+?|t8_ab{MOTF?{"
    "~KVw;-"
    "<CnOG$HWHM7K5&!BTHEFa4`oe^z;MRZu0E|H>UITv(mq^CGhmu{Y&1nEXPDPp9JU2`LI`8;+#}C=(#FPb9uP<ubX$9_n"
    "PwDS2Pj4CkiK8=fq6rYv8bNz`cm4TFCbo^O`a|AwKO+kOlC+M<bh_0c23m^+h3VJRALhFWIk~Hedw5>}EsvNcn%27+4F"
    "zh86H{9&8^KeItrEO@vGN80uDixvD1Q}-_9<Ee-"
    "9+HITg`W7&va>S9OVN5Y%wQyXn>wIX%B*(=F@SfX=u#2kzl1EtNs80n|i%w>MX*fX(imY#&d^ktL1mt%1p~e*=Ym-EaP"
    "O}jA!>TkIL{rCMJo$t4lK7C!}mu_AUVcA?Od9HRB>aSF~cYu*fRMztj~hj78~1W)X$}!Jwy#_{D*OJiV`-"
    "rfkqy*C$8q2H!kiY-"
    "=X~HO0$mPd4R$l>Q?E$+xYI)FlBPfTkc}bt85F*=%1o2_CG5nTg3sXz&6Wp74B#KUFs_BXcYOhYJQ-"
    "#SMVl26E}_02YUW5hkJK#o=v!tfdbC;UM9G&e#Zg(G9%=O<tbx6bEyc{7d}hTz&We#HOFp8?(elLKBy&dgFzdizZvzQv"
    "iRQO^6!+NHWuJ1+VYapj!vic$EM6xSz4P_!X@Y*Kj`o;J<M-+2;lHucJ`yvFAS+isRNYd^+-"
    "S)9icz`rf_8xuoP#8o`~a`PZpdI@rVEFjO-fO)FpkV@EBIt~pr850pM?LWP87kbca+W*eyA8&cf>y!Eylt2}B8BV8G}n"
    "-iR4=43=vdkBImnqyD^-+`WGt->lY0m2T{ou-*gp4Y~8Z_TstN!_IYk`U3&{fxh$X=+43Y!iFf-"
    "J{qRLo#rI4Ay@D?#X|#US;n~v*tsLOW8&((@xIjW1kwSmd^kH+0W)f6C6#L8~zmFN~;4Kg-#!t)boUGSxD*t*N=(QhP-"
    "?)9HD&C(`O=SchO@?lq5SH+du;Vh$J;hpyYrF*<|e%VDtky3lkoLK)f2`lI}JDQ{AKRzm4yx&&B*kcoJs;BE`vwg_24T"
    "c7P!O1khr6pc!3)1OR>(F}ue2BWVi;RL~Z#<<ma^Gbbum8Clghne(MpB`btihpvh)E%QQm`*NEAyM<LH$}d{^mPJ|--"
    "M^^WRg81mhq?DOsyc)KQqvkLbpO!ajvK29HBUh9SSgMVeVz-izgCC<xU{bLUkGE2!lwF3XmiNgJ3R^DJxQ(bp{gGM87~"
    "FORPzNPCaQm6Zx6`JQXD*M$Drs-U|DGZtCPR888w;~`}fe8eC}WxFl1Za0Kg*Cp2XAuDQJ8(3g^@LC4$OWWY2&!SVvW-"
    "o#SXT?`C2Etuek=)OY1i66_MiN$P5gIYXrKMuE|gc<?X))2?LwYb9=a(U|0gKI^QD5y**G13k0(?>3zPBygDiox{JeC*"
    "rdQ$<<MlR<B;~$xPZzlIyVmZ=Wm_uiFzF2Zh=TkSr8F?0-~Dc<5~k3U;;tQj)`({?tN-"
    "?%9?ulWNCPY97(<pP(kDg&iFLp?&BbMfp2FxI7V;HpHiwq7B(;IHh!Kn2rtr8!fJM$peZ8k~2@uxwSAhhi1X^g|2^DLp"
    "x9a3*=1y@R{WDdJ;yA%6^0>+3q~YCV}p7qih%e*DAM}`5dhKv$_v{8y18Rb^3akc_cU=qKaw&@<-"
    "7?ov={}uauge#SD)om5BP&y(y`uXHg{poDFU%D!21>WYt-vqprmVw6d^!o$XsB#^XBx<i);{53!m5A>&1Ox5d%(Q&@km"
    "(yxD@p`jN5JOv!e>6!F;?zDRoA@-"
    "Qc5~kPpiOasj<v~vXFMFRs4Pp`zp#3lt6ffdRrQrhM<Hgn|pjY1j%OP2qJB?|E7~Zj!H;*lHL7MB1*U)U^JqlI;yqP?8"
    "q|i58rAd}wpPdW2O@@?@LtZ>Q#muw-BgMaow8me-5f+8YJzHvX-_^Y9*o4x?R<Q>F2?xq?3#q-"
    "DBYm{aF&WfZRhHLTWA^LCx$-"
    "msC%j64H4NReL^Lw=Y`QF0Kqveg0IW%}IG1q%41{G$SIoa(UXP90NaWsR4WCfIAlXsMgQi0O4b$LE%P{hQJ$$}YUAgt^"
    ";*UqvbjEo4tldcf4^yF5?^X_o1Gg!MV}B}|s>u0^VnJy(Md%X%!M7J{rEz?HNkxsC17eTr&a5V$A-"
    "aWC)oK+0ANR<Gr&tTn=ZQxDAu(=D`F<j;HKMHEJ@NhkZ=CAY03YUp0{cUxIl~+q>xGdS<;<zG03`?jq-"
    "P|{qg^wurlxv6<@e%1qEZi0{3gC;U4zX4+$pwDR*Hx~@quvG@@SWhea$Wj|5pCGRRfy<vuLfJ@=e%25gaIzpB^8KkpD9"
    "emV8qHc?oX-!{~z;i@*6Ytoo^V4+E<wCbWW!Cq6SS!^;`~OZ-<4SqyW%>(P>1?T2c92z(>43HdX38-"
    ")}Asmuclsa*6CmJjlXI)&d<lM<KJlM+CY=im+ioo}G{ygkKcopmf~bzA5tpiXn}O}zphbm0~N)lQeVHr9>^6KSGa{p?Q"
    "fyeT1?fZ^X(vf%*$BSRK7IRzgD*5^|1(y5W^&IL<c=2+qHgpDTvB?7y$SbRcUt<A6x&CN%5t<8alib!uCq&*D)`=@DBX"
    "()fN#XNU(M!VbUvGcAh#3~N=Ay)(d!c)J?`pR#fScOE4;7=72UIW1)2qnjIc)K0|3R@a;ST90#@S_-"
    ">w9<yP_0PN>vv_Qie@6=d5t~FFGLUhirj32J*aEZXfF@+e1r}Gv)lS|3<cfm$BTSUqI%1LTIeM5xTW4&nrPj_6w(|=B9"
    "}WLjE>QQp3&-N`!G6R8GAbZgtQ5K<zDXtk$a43#uU_-QL0P)t>dVruo$ciaNKlv}ZPR`L(|x$WCavu9j(l0HDrKYPjH3"
    "{{vs*-OD(|=e2W(pP(3YDEn#{rm5zq&VzuDg)LIhvgTFmSK0f?Il0?>Vq&cU17j`Ui>3)28RJKR6o-"
    "zqKu=Wc50qftFZL$$#$ni1*YA3b_fLXdN2ckT)RFX@hF0pjI{HIV~$VbrA=y5n3J|GytC0Umn*<9def*5Ve=#vu<-"
    "alcQo<wX1@LHFqthH=>dU1bu=UzN-sG@?sjX1XaW`&@YNw68i~t6<Flmgk~la)oyvRo{#5r~F%k|0Jbjy!+!2%DOxN@a"
    "a6A7@Tc5atUzFc`}~XV8%yG{)LYj$A!WG!5LO*|3YF_4_If6gYMXynBL3dzDrCLzxs3le*QB-he*T)_?eoY$!<0jt|Z$"
    "gqO7d)%IgmRTP?A9&%ahgqnfgwfd>v$(+<Bn-L<*3Y?A%}!FLPx9EjAI<v4gs`db(~H6+6_Y6_vyK|UP-"
    "h+Vicmhm!9x6a0^YB_Q^q~AvbZe`d}8X(O8I%D}Iv;g)S^r@1rew)H|+1oOT@v_b`+D_pB?qL*wiuh0SJALa!4k134V?"
    "vr!Q3@Zy<moa1E!7qF2P!iE{@{K!f8M@9b<tE5efdqL9A2&ffI_5cerP#YGTHB~U_l;2>TL5oFaYD?QbIKV>;N<>Vv?>"
    "r-;PMEr9tlU@$G>ahM1>?>Yz>l`TSdcA|(cH-)Dk8po=zDeGhDK-"
    "5AN2&*K^ZSNml~SRwbuT3mw~`!`()Q{WQovwO@y?MZb2xkrQ5eD3{ntz<tc^M}5PnDZTWjd&4rUfVAK*yzWM_GEN~>_S"
    "+Ga@wfcv7*>FdHph6_;UmR*ud<@s##8M8n4Imm0u1l>KfW|Ch&%fQOq9zjk@r@dEgm*;+dYS964MR7O<&&ya)h$Vc0GJ"
    ")*OEu<Fr6kzQkS_5>G&yU5VA#g+<`Ld>#=1k6!z}I(?NUcv`hty0@V`64_?AZ_R-"
    "s&uo1F6(QoAs_Q*9cSGsAN$xkbDD<P%kZv0=o&Grhf8YHhdctu3LvXjs=~-"
    "b+FL!9sr;9}4&;>RCwkrJ;Lvf0hmnD9cVZm?eu5TQO&e_o+UM>;<o2Z>vO+^9c;ciRW$0MNfjrwY%E|RmXuy+Fh4FiuT"
    "u>4t0#3xYi6?1YJAc+rm*ZTLwS+HdQ3fH=LF6obepn8)Vs|du<dX1F)1Lfi|4F*O4YnUc+HLQEgGt4_`6_X>nL6zpE0L"
    "1`aBEk*;OS<WsH<zx>karyy54!%nzk=%r8uJ8#0HF&20HOD?IG)3|nj#(0!~GBOp8a<TJ^5%USNSghPhTW(DYQUAQ64<"
    "FsR`-(X>~0!z2Ye-PmFN@2ddm=@ukC))D`_kYX)(IL(@$!{_1U+R^?~_l8<TsV%d+s&bmhMKFKs?wtz_?!4-"
    "7)m46lhs)$ur!DJ_4!0J(929ZFup6Rso#D+Jp5O_HNms15^M^2q9gDD7*pJ5s~W!3it2{2`(FHb}OQOYwP(-"
    "Rf=SF@jnKH_*PUG15r16-u*vUei@9Pb<zEu>P0_pP!j*1(%?iAkphDU5z1Zjc!O^-"
    "mj8%d>W=6FUYlnR^s`eOv*2V6y|DoVXtVd+Ew)q!5NgE~Kt#2YgXcPsW$B#MY`^O2r}og4ze!_IBTN*5;yRxhIbrQ3zC"
    "AlV90N`BWJIzmHAv4TQ%q9I$6o%tc5pugAKY<*~_^@STnTaa*lec-mWGu!hR{3x1-"
    "ma07@I+wfFmag9v?9^qsuCL)E=dVDRsFB;RkV#2f@u|F+@dWjJLCA)K?iR<OrM57MES!k_O(9^09;q67yEFe(;u)i+H6"
    "MmhfZDhkW``ch5nui59XYuqaod690i7R_76YDAKRJLrE!r~u*Qs}``Grwl@;lJVl8(Ur}d&7)qk~wT#lB)eY>ZP-"
    "*?;|;L7TTBqk5K|&j+FzcS__nvXIJ|3j(@fOGNTS1;CgTX!&)2CYY<fbU>%EI2opy?EgKPDP+C(GnqW`>{7RZ-$_fc-"
    "&N{d&n=QvtsDhat{gFot!}}%xO|s<zjvfkK-n3gY;+|%BN3VPYpNSy$;&guiRBC`FSo1W{lEK@-"
    "kgz&i7~)ZOqpy*QsG@WLp^@zI4HL)Sv3QRogn;eMVnsnlw{CPINq__ZS(@<uDJnNsny3o@^fV%)#+a8^#9&ZeR;MulaS"
    "ndtJ7gi;Mq&O1f2){Gt$6!C7;BaPs!|OAjXJJjZ^!+jR2ef16zW(r59DtQj$>7Q-"
    "E;c@3Q18f_I>uLuSb++7iL2hOFnb0`>&;W$c@<m9;J<k)H%HX%|3KCJScj(zK>bn;Qt`fzF64+1Dt{`6TRy-VsX<8L{v"
    "YGGvep8{1F6W+<Kk>nTiI$@ti0}mjS=0&2bAaa38W>Qi@}L1-"
    "o(p)s!VE<1n*4(2nzCNbk!1Z4;EU{6irF>mB?6#SzTN1~eOd)m9S=vivR~=lOmmzJCvub6Ru&Vc}nr>P6xd0hWPYC+CF"
    "PNRM**?eNGj<Pu2$)1NL3uKphOSy8ILJc`w~uX?v2lZ2#Z^xvWYInAl8p+fWUG3shc=TTg8Da^nGuPq<GW$b4Ft$9hvD"
    "mzZ!$H1+Z=K@USf!TxuvBGrNGu3<m&dP9nv+OQ2gM}iH`ATwWMgL-eK98}m-WD1F2Nx1Rx~8>|_!V-"
    "{VLS{REiZ~SkdA9`4Hq&1ko>&g(*~0c2UT-"
    "E^@gVtTxD&wDfxE3>RK=W1B>cl(i|i!5!8``p2s%R{1I<89V7>eei~5#gDaDxY<>5I?+}4Fic;5UdHre|?PPv#ABUL$%"
    "2H0jj=3rY3g8<1B1e{-zaP1T%y4_JEbvAEDQ<;tTZ<>>vOAZ~AWbk!uh-"
    "=u;jr8;A@N86%_solE%$5fL|{7wuoE$g<m)!L^_zh|C3Ic@L*90J6nK>=TiKZfV~v-"
    "XD^cqqE;R@;!g3}6=|Kqs%EZ(usg<0pTSrQB99G>zojx?Ko1l>Zl+Q-"
    ">CV|t$H+lJ7gTn}@%AJ@At?N=eA;>}i%jf2u<+*6>JG29Jvtm9zLl?odHnPR4J0C{?avIeh=7)<K4s7vs3pI@)@Xj3(t"
    "<8;bx{fdaXy}4<I3pLhdVtR9Z#AO3Xl|Z=9=1`D(8n17zo@iC1E5V_HxYugqg{%<dHh~sgXpkg=C)n{LCXP0w&1-"
    "^G5}$BY&Z>J+af-cdghK=vM~|>L^LJulbn=4N}_Sy>y0#r#$wHI{0Ha+mrV@-"
    "Q05sTc@K)2N=B|R4S%mQRl@)MEx#%$2BuE{2o1`7X2-"
    "5}I>Se4+@{q#gqcZ?gjiW&PZvZ0+l5Q*ccx#Qrfw!EY+_`QhJuQZ+DRmD>OnF9`xDX3FR00=+OqBkDti>)=TLp%Li;_k"
    "V$lKs55k9(&|kO0r|6P95E`%E<w0J0;=L{*pdJhWJ=v|N<Q6gH{4p;?1U{8l6UGOdtswwzQ7Z%hC{Be+eq2vMC`OQpRr"
    "k;FYqD7a=30^u-B>IDy=E+&pqH*$qCo432hp;DX4**5_-"
    "U}me4&#7r3M`;%C_rx>xDtoeGctdyTsltwa9h+njsnhENyr_{*MLHfmPr~YUtG9!t^a!^D)Vrz~o#25|TQL8?(iI0Z7E"
    "zI&}1c(JyS%Kfn1tqojTSPo}T27*=p9r&E_HyjU|qe^D)$w|FYRz?~TY0TZVo9mMjX0cfFgpB7(R(#=QA4x;jrBzENhK"
    "?`NFhKIN+TD6JULzLwxB%7VIaO4GRu;pj~Uua0*t*r#yx$FOs3=ey1pyjPjJ(Ehb|G1j~>4Hnpz9jPf^9Zjjv2tP{8om"
    "4lO|9s_Ijs%=uy~-"
    "tXg#l0{0@WMZYH$5#S384XB2x~G$1wrT`*BU*;OHkKv)n<hi_hN^a)>Ksdgfjf)K|5pXEX;URx}{Zb$y7(CkJ4q`+SH+"
    "}#wk`G6AuTm{`Q9XhkWNtBmYe21h*d}radH)(HJs_aAnaKqdo0be%3$l5YA9T3A4Gk{k|gode2iee`KZgTj;2h#HI-"
    "4H|cx(*nvzqkdDK5s#yf2E87VL<xC%Qpnbg>$v=w19P0cnh+*ME>A2ks_7=C+LbpigFAdPbydFE!m!5x6eTh2JxCzu!>"
    "6nF|0zHaEs#EDpat6Qa7y}egqgchNT%ub*n`HRV1sA?ukzKc*_Rcef4k+?Md!Y$d>>TSR7pdhL-sdShhUYd@yLJ?|_9?"
    "imQ-)d#7-"
    "$#xE2AhyAIp(u_~=MHb&3<i(Y1{a9KLhp;`+4rzM;B?=C}t0gcr`Dpl=<|}&ViLo8ZF{8M7nj19$Du_9^r$ROE8JJU4)"
    "5_l|U$Bf72{ruEnyobeh8o*`%(If(D|@lj9M{ViR702f%z65m%h7TG>FJUyrQC{}WLj1FXKsFOM0${U3<=E7got_o1J`"
    "4BaIzT$IkxTTw1MBEBH0Dn*dE;sQ`MCK;qY4M%5*Y#RSci*|D+yf$vUaM20jiJ+}#xb`SGEitnsIG&!&ogedpj(D&gM^"
    "J-"
    "jy<7wv%noG>yZ5jQ6?VvV1ALgD4Ldx1{YwLarWp89J5kL`FM5?#gcQ}Z4C!UzX^vHuq59}KHwP+)2R!SB80&u+`X4e<U"
    "iaP(zNUFFPdb25XBSH;W#ls`7lg-PnQDO$Xvo>UOamcR^L0bZyo?zVma+R=!VsLpjZ4=6xJ{;(pxZ=~OeV(f|P!-"
    "d5F$0ipcHKI8F3uoEh*b(tk0zNH=B)4r7ob?0%MNht32DS1hf>~2}^SG9l!M3d5Is3`m2}VT#k2)sIWf#iq$@xYH=7yD"
    "x=nAjNs<kj@lB(7K<s*pnZY=qRIe(aDv*SUYoQIBjkX@widl5tcB3D}7K$<67rsvUk3QG1`^e8NCq|!p!?)u9Bhfs%p>"
    "sT)%e(ho~qf&pxVI<;2R(QCC2p*3BAozWszHN8Po>b6gELv9F-"
    "Ly|c4J5`><xO1x4dS;vY&%C(1F+DjVtm!dM^$6r2zJw)Vq|Urb=y~W`4*niKQr<_*)3k9=Oah2rro{nwGc-D_68BqeHs"
    ")=y&wfvV{nDU)O9s4GdCY6-"
    "f>L;w1$@srsh2ZMt^*+Z)3_AiK`fHBm64uSYBBGitfc9h!l7|as7IqgLU*Wdw6yE^WCvNUriMN)mrR2d_}RAJQUI+sO>"
    "wS$0)?t!RpMhXQq4r8*G;1g1JVd9(Q@xN^Uk&!}bR<{srotD$!^FK$@S`K4GhwV&;&;H%*xty@yLogS>1)2rpOw${2O7"
    "mX*yL0g1o;AafsaN;zKT*M99~-jN3Yymmyiq0lVvHY@np99|T;_^Zt4qD1vr@~<}l!Q~;8H$6Pzd%~Qrv-"
    "7w}3Jsz)26zuvW(r3DxOhk^si5QcOzA`qxTPiH%_qs<a{CA!9;P4w?Jv>uhPLQo-"
    "U2OU)`q`2^PG*l?y6uW`<yrcE!YgSQr3iUDjbASb*ScZG06cYpK|3gI#@9PS;m>+R&bJo<=zi(j0xY@(JiF^Gf81;f)6"
    "+Vi%$^OMdqox<;A<&!~8F@&@zt7{hloPp;`L?$B~^%97>e8YR-0Xc^}&}l-rhiMUWhis|S?;dY-"
    "Ol2BeKbCO|t#xmhh{=HiVD!@t2b1L4{La>Tby23d2CA@Mnkok>*f`0d^%`B7Wuy=vS50WmExmvdrB8|G;;?yps-Fu@Q^"
    "BP$;BH1-"
    "hye|VvX#I)yXj(^K*cFAfFmk6oXst|s*N#^MQYB0K2k!x|k{|%d1^+6VVg9>r{2rZhs4_eazjmq&_BZsOeAl-"
    "%7gVds+`i^KOG7}DY8Z*QIYj<H8`41+EP1rb6wU+%2*pI`fS7Ly0=KZYzEK*O4Z0IFIa_?aE`>VapdKu;TzG)>pD8y?3"
    "orP!Lz(yjG!2JVxMj6`sB9GKBWg|G?glZ%JR;d`5&>oHdYaI@{zR+01qEDzJqBK7TEe#6*=k;_UJ5*abA%0uFJD?B_f2"
    "Z1q7+hS4bASK<RB3xIGl@y?9%{c`eLqZ9uoQ!H<WI(Ai*Nt{d4fNmT|Ssiq5u&@aS-dzrDt;Kiucl}dhQ<pZSt=&4~<J"
    ";_Mheh2f0QQ%kljmiy5b;XSY27E7IXg-"
    "?A~6$fmDm31Kp(Y<;6uj(gf&gUk{D869iJ6wf$UZrB9%ys>K@BTAea_Y(s}uVo7W03RL`$tVuCuRa3wq<dZAq!r?MX|0"
    "w3;~gjfB>5Z=TPwE#z&@a$gv_4eIlPZr_8D5j4+|Rrzs}FRRtl6P*`IRIjK4C&bD62e$E1~R85FnxK+FR<IK|LT5fUx8"
    "br$~bB`j7`Oc7<kW_ADoKN!e9?lb~@G3hsxk-N##|Cs!r>pszSa4I(d-bo!hj5OT9?PhfvtBxRF*-"
    "gfyf#ceT^VkajlV)2SBs3K%^7YHi-"
    "{7T@I!|=>qe!s8hHOj#b>j>XW8rg9|4&vc>FcPvjr_h$WkePKN&e>m)4l&60Ny&U&3Lun0L;+a%aXEZG~_qZwly38$zG"
    "y%_|_-&>bq4;V)tD9t=pT^o-1C`puyPyE-"
    "5r^k3XGJInNeBaXVhMexW$e@?pS1J~kBqBPzu&JMD|wyqI)L53y;pM^7(C`sSm*d@B|Jr^T!y;pNt4^@C#E-"
    "|4}Y>%8*+EDdo<8qHt;0{|VwFy{NbSm_hqK~i<UOlEJRx-"
    "n)dnRHA531a5u+LaWY%l`qLFLra6V6+^7z$M2f$;e#*n<mP)BD___T=^zF;s>fWCTRS9wD4XArtnVyrXnq*YoXYj#KY%"
    "S%fe+OX_+=?sryzXh@vh4d7##_BbS)f&vm^>9)(cp^(gM4)b^Ny>th7~A9Vpv{WQK$>9$-"
    "9yi|%jW)t3{XgW!io>Bt<TZx`p?-"
    "$gCz`>(4dr9XUcdU|7|ET(&n$Q9OwQ(784idjbqOd)H$VTD6&x|wvrDstZ9qs@Cgwl@*(q8t%w?{C4jPl{_q@+Xw_4Fk"
    "w3g`m>^~l{c1wfw>UaiA;n~X<sZ8wUwS@uF}B~{=6Sci<7+(D;_N_eO%u0dcw(h>@24wm(PL-"
    "}U_I%4@S?o+GTv9DTTbnWRdanmkJnV}RfTIMJKebORZHr=&#Qv)*{e_G?qPQ7>9KNfD%{5XXGN~l03Q}7&2uPgwIMsh_"
    "Vo6hBr>ZwF{e?zALdxal}*y5>dzlV_ol3c8?^hk%t3aa@uzEhU~ljF&34P^H3xSUR`ptEFYz(LM$qD_tI4UY@}#WIRIl"
    "cUCWozU&+RNJ}1!~Ybcz+KHTFKH|QHf+&T>XK4t^gzlzs?`5&D_%GOEGlMg9kne0{O{cgi~S|eDMrgZMNu?PwL!}#Dro"
    "f>LJ%kb4`!wi`Ye8E+ah&N?bHcd`2NjeaQ$t?u1B{3@&qv%Lpjt7eG8j?JMbHhj1l^%691p{#5$$`csFBILcUtQxK=Ea"
    "gz^Wo$(i)doN7I(;ykqgg4(I4qW_3QA_b=6hvEBTF^HGs?Q&$`Tj?hNyPVs{PapB>UgUj2uR0AEyI4`nq%DVfFAf9%yL"
    "E-k|83-"
    "N5x0HUqE2IRh^uWfCAd*Btb!T<gQ{^z_$nP7uJcCmK;v}$d3ae+5UM#>LID>5D3t#TLUmzu?>2ekY@D@Rm!daEihd8e2"
    "gDWtk0qwPR4n_36nPd)Mdnc#4@|Y~f^}bdd2|5)=$b53SJ+ymz3tY;<VHXwt)*};EJHb%Dd+?MNxxRZ3>Tf+isu^1os!"
    "l5=E#h#JhX;`J%dL8z>Z7TlQy3jrJhWUxF!!=@QtkD?KQJBFv=VNyy{!Pi`|Su3#`at_Ew43DlA{O`aT@m7McqH3-"
    "pDG5)^wN;IC$^Hokl4svrqFj3me92Nx;;I<{Wg$%Cj4x+1<$UYuieqw`fID`B4O=~pEHcW$TQ716iAK<qi#O-"
    "tBB6Utp2_L}EAuBvzd{jr<-"
    "SsaTOdA6T;T7;6lq^8?Gr*Q9OwK+Qgb|qC4v^H~T6VOgjC7Qlr9~`>~Hq7Jm$S!991dWwV5EZTFz90$yyz9HU<u_{H1="
    ";k#xuI16!&nnAP2G$vR$+Y~B*&n7z$p<#QKbk+10GrcIab)A-"
    "+tTc|D#;rK9^r4egj&jawXp62tG6bqNvj&%uD%8{3eQ8{d0Vk#BcqE)nSmnNHiG$US9{y0C4qX@tghUB7p;STiPpV)yD"
    "}EcG4;U=Kg;KRE2dc4`2F>E4MKmzmUY*A-"
    "!j_etjGOO8YjfJ7A%2_V&%4F&=0GfD=Cft?rKQ@Ae!3J@eL>yO585CRW0{h97=obNTXVv&8p~qIbRkW1XHr0{8y^<`!-"
    "!tuz_avM;-^+ttTwO+pO-<FuH6PQ46^EAjIln!d|`Fk;yRhA=*LL56|=my5ooFmF9IG$(CHvg#@-"
    "!Pw3qyzO7w#HEt}R?;(f`iiRGzcIuv(N&1K<kC)qI#2Bu>QW;B*-"
    "yDa)R98Z8tl3fb)G;!!Dp(h4@r`~cr!o%yprSXISwB6^Kre(x^hHDkblH>#qpXH*()vpaWepRys9OAIp<L~sHO0(vgp;"
    "QOp%>Oo+SwYuH?4O$vmLQj~znQDbt()af6~Aa>0&tM%ga_elL{EKvI8Mf+vowi2z}t?XpIEE5@(xKyDuZze8=<g0lV%!"
    "eRt@7Ege=-"
    "J5VTL7t*KO_ECh`DxUY69&$tHAE30za=Tu#XHXJ!G*Wrb(jqRfL1eM4Da}C0<!G<>sA*V!Xhcb>$~+ND{UG8&ZW@-"
    "=Rp7Ob$lY^@<wH&tTH`6f(r4x>sChq<~wMzten}{Fc!TB8>R2XrYD6aTYg9&1=~je1BQdIZi@300p5`6xRLj$iex7Ieu"
    "$aQuh9Ge13}TH$@4`M*nJ4y9X$rmCUH&I-tg8fS;l+-"
    "M3vSteDLFT+biHl<{jdcCjYAC6r1(ads8p~#)C1xi`))uC{AX3@PQ|_xSUADNsXzc8HULK?_e~m84gz`rJCJ&6qmGtlv"
    "^MbaFT&bI0$|KAy+CGD=k2-"
    "TEXz6IJ~{oEgG><Qg~t4^3byYdjo0QCr6CGVuj=Q_#J8+jSU0wHj{QEzLPZo@dB;H36PgU`j_}=355sbl{!Uqaro1_S-"
    "=AT3-"
    "owWO~@l8Skk^*ktEe`A)l{cE3N|KIiqs`>feOJF=5}&BQ!uTF$cosbsmKI8ttldHk4)nrR)Ja#aVME*z0#fQofK(p-"
    "04i0y`&tuuO&kGPjA_Z)>`v)t&=aQ|Y-"
    "l$B5%4H@%kLj&EoH_9*70z!{qJfb5Knsv$?KD7eGo``Q@lXZRxkmaEs!7<4OPSQ&ofUz*q4+-"
    "B&BcYfbJ@2w;N*CxMgT6>jH2lsnBEUFqW57CjajRg{PZfQ^eF}TA^mPlnyUV9Vsjq|6vemhU~{%p;(`)C9JAe<m1Jf+("
    "lJLEAyUBTxEgeg0JMx(r1J4OTm%8pTmL~rtazD@evGmg1PZX>qb!)l?SL-"
    "GOuzke<FyW274vQp7EXbn=YsablPg!@yKBO(C+o#sM=<6U9vXz^@Ksy8l>OAc$8zQs~OLRbO-asFRj$gp%Ql?&_<7I~("
    "6F*%dJ&6@lww|^o4_dy7vA=A&Uo<OtA#2y1JJf8|tnUO3&M<xycI*4<e-O#bvc3b>hu>U&|xM`k*tOc_-"
    "8(RPXyI$uJEjIrR5E2f>Mr__r8&i8?ORJlnQPLX#i&hXJh_m}CU}f@=hdtFUv2^M{iDG3Qg)t!jl}O=8XL|x3vF@W%Y7"
    "yYINo)V+c~vWW;F|3KWt@|HR%F9iM@Zz0te^Zw$(}8hn8_VyKGcE$bl}ig|0M>%7_C3de}sSpmiTabe)oxIgA2(30&T>"
    "yz#Rp0$^iY&VCxOZY=dQV-j_LM1EnYcK38;cH)jZLdog=Yzezph?DKJ3cLzGCaRr$G9b{or0jGK1Ws6P-"
    "p@27jiPEX>8>{31_qV_R$i4g)MMf3kc{orLO-n$Hpdeyb=I6+`{Z<12>Q6WEQhYjFu{KS3A-"
    "~M5Cm*za4&1eHWEUI&dEIbG38lIf9Z$^P#wI{WT1WvPZf(`O{!It~+*J#bM7X3lvFK04MCpt0s<i8Lr8T5EM6|vD1Fii"
    "s2Dld(pE07l!KM4qf$Qw3q#Un}4a!;o){KRY+uObeq%}g#bOVvYXDei~SX1sZ8xBAK@tqhVLU*byM3qJ5Zv)>ht9WXMQ"
    "<@sez3L(W0V@TlCC@oof4+R^rKm=ca11mfRrs`lFRnEJ+TW_|s>*;Mg%EL^$w-"
    "8ojK{F1#ez5$#b^rvdnb)fo)@}Q$IxNnS%-"
    "vlnt0mqB_@O7DzEhbw8(o&4CqIcSd$#@9AL3M6qfc@dmP=;P}>Ut{}V8I9JgAwH4rsF$=^%SaB_ioP>?bn#X~m$^L^<#"
    "=pTCOb*T2DchJ}Pe;-"
    "6UU4tsTh{$dLg1w1`jV<Kdxbt7N{iO=Ad(Q1)!@03m?Pab2nYK*&Qh7`RoWk#`Gb=@cu8JM!JkY*%dXhH)lK%doq>II!"
    "C|4}CMuH+VGXz&PG81EIo3jr9TT^%-"
    "8Gt%_b%Ir(_(#Ryd)E%sjpl_T<E$+J^CT{S(M;s1uITBd?Nav~BkyR{z0KyaKWZcZZ1DTh@QXXxG*z{QxQ<cvCIP`jS;"
    "yGUbDSdp^`L1w!Ub+HtpL{rs~kRonH<(_acb!C)pBkCW(-"
    "3<sL6vQ4k1oEcw`Ywt!*``h*=7<Le>@lR^elrS;GrHqu&iBI;bwIS2g+0z)TJyLOUz~Nr%*zKAv4#s%cfcMjOEBOv0O%"
    "^DTss7<VB6t5BKvv2W78cpM+e5Tv3wgjZ%&QmdY6b3;e~Ih*zv+FTI3U&A}@IHjUcY<C8#btkk9LTESut08v0nOxvt`q"
    "kD;k4V~tzI5F=1^-"
    "^G)>In+wxhB6PZtN1i4Dl3fJYs`&jjk*h0B7)#{D+{mCZip;g_R1Wu`R)32H5mC6km8lYE9<7!))B5##eNJ{npMp|R^5"
    "a4ADJUC~Ap%ZD{?9S<e|<<4H-"
    "9TpGU05=O7$a@{N9>kE$XN+qWu>sovsvk8*f)jN9EPfoOIp5RU1TlTr1ky<Iwr|D&vb?OV6Iy+*pO)dDfT!4lBkgK9e7"
    "8`&6Nile4Mf$ZI9-lia&WhZ3OiG3Y{takTkgY>ny#DxB+m(0bd8aVy`+E=-"
    "3s3Ykccmhz195gWtu7g6Ur<?Q|Ao8_c4tmIKL%HB_@FI!3vj0)2cB52h2f2-"
    "2jzZh0b4Zj~soCH5RI!w=3HQNF*KrXq(z!-O9hUV8J+3>DU553U^lq{ke@M^l~i#i3t~*OA&Z@-^Uq`p!QcyYl8jJw-"
    "e;5#HJkp&XZk>R?WMx9H@CY%wjJ7fys<{_2C|uHyINEBY^lYp;bxzOHVDMTkLU5`v9d_y!52N$!;A0ekDdZOmrWG9ohH"
    "z3wbLC{euvR<>UWo^=AhFd$@e|=do8+XtAa+12PUIH@LH~XN+v`{D>3)ZWRIZT@~}3`~Oyb7#a`aE|z0Ui<hzQ&zJ`QM"
    ")1(WE~WkbuG>-}s;QrWz_yb9(g&O0MW6uyxyF1==ea38UWTtFOC6Dw3gw-@S>)%i@-EZ>%pl7-"
    "Wx?pLd`<W=WHIDw2j#{`ghil?=%i8r!bJ;E|G_;^yfkC3Qt%Da0+(C-"
    "sq(%F1!#!?)@d6*LF78+*u$S2_XxP;%8R(@VVdqK8ADkB{!jc;R`z5SmQb-Rs+=W`-"
    "B8v1)gc5Oc6n?7?P^e4+7fn}UMd#FQg;yIDBPKcLKYRlfnn7E$&tOdb=K}Z5sleMBZg-"
    "{=Q#@F;Jb*3$B~Nw(3e;ztC?Z}aNu}5A1Q4v=zkVcLZe&wNT^u=7_wYKzGe??1E6T)yMS|NkoZ86{(=inizOKVKZaP*l"
    "sI4_dxB{(Z();->^>_a5_}XnO=HObYeQMCN%oOFKd^^N-f)P5ea9pFn<e{Fg7*agkqL#ay-wTCM#^$aHJNR`7d@2#`V7"
    "%DlEnZ3)2fM`-"
    "rG(;+h?2611Pbo8+5fCt|TqOENKG(#Y3mlsbH|PY5kQHHGli5q(X%EvXY=2dJ_Twy4BbWnV|0=`zJSN%uz`?tx>Z=_ny"
    "<?Naq6pZFuug%yQa+%JOKPX3#)0>k@qZNsA@bo&qcYpf~qvGtV%TuR?Zk+}>?>32nBB6HR|JPYEXgSoR(xcdC0Gb6xor"
    "(-"
    "T<kYdkE+M#tl8j_4==y(|clk^8;(M02GpWy|%Bpz7Cnd6)&MeqtE_`2($8_1t<!hBeeJ2K;2qd_o+7V7q#E(T)rNpH|l"
    "S`PdrnoR`b)<$%o6jAy$g&iL3++(_O4{oTs5Q8tlc{=Z8X_B!<Ow?JX2`weq@Z$}3Jt&-"
    "Jc0F8=nA+a{3n0k<54L;C8nbH=|FFOeU7gR#Ig$K8M+#;=cEYed%%$c5weDvHi_ZVmZ6iZCk&J=_FZMhi5+VX-"
    ">;TjG9kw>FFB`G!lNg?dJr6UP0$k5a_uWp^smgkf$_d;$q%!Hc&4>ZtOU0hW`_O_^2v9TvP3KNd}FmUiizg7|e^NSz>T"
    "G|*aY#+EFDtA+R=Vxw!ZD;(KB$-(NW&yR+gU31H#)BP862)^r+Ee!eq<@+<8}SPO-"
    "c8J_wU9thuPk_C%szOIf?P|ve)uKCFs^0*iTR6*w}r%xnJpUqlPH++blJq}n424p+^A9jZu_&6nO*N5DfcU)0lRpbiqN"
    "f#R+2WjXA2$xr#8CH5~@?oP<@v>@3RNeG?g~-kv)*;YJfWcoN2<$!L6MS0FQHrEkHcDFk<=&9}Y;g-"
    "aZBZS`CjKkuuCV@rN&Z$&>2=bui%pm8p|$?R!fAYh7!dMnz&-"
    "PQ)u0u8p>41Z`1#e%GS~nMDu)kMZ67Z!tG1;}rZ*=s}v4xP(z^J#f9d%DD~z84%&*9m8o9t6Xmg4%!b^r+6_vSJUW}>L"
    "URFk%<7M$v;|ZvlN36gK+Ec82QL`oJ}Lg?uP*Y_VU{%dL<;nY3_M*DysviXk~aJ!<<Z-"
    "Jgo}=asF9kyyc@Fc!(M4=R%>oQcPP5^jf~p^=ioguNMQ<+ahT$^o28%Wfy(2cwj9h+q#f8cYBHe)#D)YEE$vCEQ3!DqC"
    "$MJ?66jLQ^*>Nv`k9?B}!Kb-B9ZdrN$==p7|opr}=9PJaM1k_dBcrK5)pwJCl?}hkg(s4ckh>S<9XHOoE*&>R~+q-K-N"
    "_LN8l-"
    "%T^{ytZb0ZtQ4+P37hEPsWsF9ADyRi0&$33wG<xNim@uFUY5xJ=W*qX#u;<~%0SvM@nVR8(C}7(vN<`3aP(%(N<Q#;Ch"
    "rFTd>gaOVXI(~=NoHo4Aoxa7KYW`();kBm}Eo%p1nJLfHuV<Ipa&~miGS5oTrm!y?X0d30k=TF<XJ$AkbxeDJ>eP?HV9"
    "tiM$Cl??eAS#Roe82=};=&o<ogJkG{#C<6rkdis=D2vB<j{~jm+eYgbjVE;W*WZ!?|<u=~R_ru7@95@oFz$**@>p6l<!"
    "V!iNxQ&{jHEz)QLuS@7wcTsz2&4c2E>_oISVCd)#PO)qSoDNpt{#{x!H^f3*tI4A)!N;ssNY$h2$#4C%4-"
    "CU*9vx6^#94jdRS`!L&;Kr8q<HmVCq1-"
    "QC#Pn%fS0U4Ja7F5?BKO2o=0OA|O=!9WKqA5RLH4*pKGHpnO%?{~j3tI*BBXvM`?#lbsBonKd$BMswpPUFjq(R6Aq<Di"
    "^1wptj_r)}mxe|F_7gt6Qa}o`(p1*U?n~kxnHLeL<z7>m#5eTXzOQI1z_=*lL0=tA}R*@2<f>F#q7V3D*}UJc<)UWE4>"
    "eABGY=rHeEGZ`;9eDk3D!ly|0zM`GhnIidusYhvejlusQ1jC$>GZl5(H3Um8t9}572f!&gkoXOy;6YDPkMWEaEDTCbHx"
    "!SfZgdqn5CT#dJB0+f!>{U_#Wd=mgC7iEtYvbmSLPH#a=AQ7{0`tg!EoIICzEnXgho~S6LrG05JRhUZ#~zEYgvNTkFQE"
    "be!=_Ci1)LjCE(91mN`Dhqtd`!{Qt7hQzHdhW(YHjoZ?;Cw7WL&UaqbmYAoM75L59pJFlV&@PAx;x)QpJEv`BfN;ZnDO"
    "839P@@&>bvb-73YYnWqf<U{3R5fJ0yTg<dUFM%+T8z@pYism-}j!+IYotGs8+^wv+p)g-VpexJAri|Qv9;zt-;Jj%$>-"
    "B~Wg}OPSl$I~pQW4T*3FxzB?4KI|45>++N4ieBzi*=!EIyznz9AJ_9AOgOmYFO7$mYOLj$h)^SscEApc@H%dOvee$Tiw"
    "bwCo)K{ZO;LMcBd({n}bE)kg3gdOK%o?=~JW?SMT1NmgLHee4k_Cqe(u6O<DY*JPhcg*ABe9lr<w1Glc65@NOpoP}MB_"
    "2<bpdZ#2fSGBd@F&sPqWW-RX(6ZhIm)K6Oxx6Do^m(GO=li=FqK^y!Y%njxG8y1YoCyG<IjEHmzNiAVp0wifu-"
    "G^N8}=T}!tfU+GQM@x3`i|NRvN(24V3Bsg&~{(bGA-"
    "f<a<)p{2Z09lnYbgyQtYyj8JdkFN8|~$bMzWO2pRNVhJp8Vfd;JOT!E8GjV$JsM%xyY}Ulg1rFJHoF`rW<I_>SV=VskI"
    "J}-&h^#*Vn}T{T@GN-jMKwKOR67AJp?%g>ua?*uD;8(~Gd8MERJhvz@uX#rNBU|fd<09}&2xE_n_NZ!F(#Pu*l>6CkR%"
    "r*98fk=glBJR0!_|wf59;T)HR_k-"
    "*;CW7?^|VVQIz^<S*VhxH@5_8FUH&K@`kqfVir<CP)~fnXw~}Yr6t>MiAn2I59l{)gI&x=Er+v-"
    "WcU$SF4%OMs5v;dG`TlT(%1UQ=ACc9TVxf;<}9Tj{D_-"
    "2!yd=y+v#rIo($PD3xa_6}}h;!o3lwo=2P*llM##9X$7)TmUry3tWW{41i9eB=y64Dqzbjm?P=4)BPAwkGBf|kTGY$7`"
    "1RGx3~Xc&YhNn2}^vn1e%7q$hsx~YWamFhhq@Wp^jGsDgDwHzxx-"
    "9r<(tyHlQ>BDGQjeoa=(bXl3tNy?p8)SB(OPN$<CTzih(*Sj~;g|0n^Qe1$D&vv88}QNLA#Obl$46ijCT<vw%R(&GbQv"
    "?FY2q}<fU59qGsf1P&Rjn=aO+U?|?)=*NQ*VbzsPCJU#A@UQne+lP|)gvDOZ*@URI9J_7+*g>CPCCZoCa|w6Egwlq?O4"
    "D7$?eQ*0pi%QI{znk(cK*j)=)dTAWdByfL~_-"
    "MnA=O5lHA$`)swH_+9912V6=nA^#OFwjLP(&nT>sIT!XJat(Q}o6)w`);r&S)0Z&*Ss+~iAcr9%uZ!T^;o_zCAl(o$UW"
    "5;hq+F8P3D7A3S-&#;m$Z8Em$Ffzfb)<c>%R-4&&B^14jU2x-"
    "#jsL0PaVN`pRIQ7av#oKZ|2ixv(=I`4{p4Z!Oa>qJ#=%R@#yV5!a7$<%NvHlLNj9`kN{MkkiCRjnGX}D8BMY+;F)Qx3S"
    "V&B&OiL6FEKr4h?S+ZA%NxSon{LyXL#Yj}bHYpgtux=Z0zk>)*w)*$+cOCkIKbc`=bC)ott^O~tBlDf*89MF!fg<4%=o"
    "cop|G=Ajbvy+%YCr_hemLnbKzi_a_1!Y_+cVU$$Q+;`)<KipD)s~Ozt@Qerm0YC^`5bT48Xam38{m^T&SU6$;)>+oNXE"
    "Xo+eg4@4zF}SXp$xT$0_}mjewut&G<m^Q$uJ-QoZkwS;@f^-"
    "_Ub;Iu1j+!fB&4MjWGG@Q<)q9pW^b?Y1HH^hB|UcUL4BBpXU8*XS_3K;QSZ>>Zr<Ok56BX{dtDRpKpN)-BKKDX$=oWu-"
    "*XxB0^R(mxCY3Q1LDGg434DM|RS05?1J{T(K4a8Rw?Z7f`=Ohd&Knh2zcH7?c+y6;sF{AlnT9+2z(EmxpN0V&pu=Q##n"
    "r@K1Vmi{L6EMHd7B"
)
# (p, a, b, gx, gy), 28 bytes each
_CURVES = [tuple(int.from_bytes(_RAW[i + j:i + j + 28], "little") for j in range(0, 140, 28))
           for i in range(0, len(_RAW), 140)]


def _aes_tables():
    exp, log = [0] * 512, [0] * 256
    x = 1
    for i in range(255):
        exp[i], log[x] = x, i
        x ^= (x << 1) ^ (0x11b if x & 0x80 else 0)
        x &= 0xff
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    mul = lambda a, b: exp[log[a] + log[b]] if a and b else 0
    sbox = [0] * 256
    for i in range(256):
        c = exp[255 - log[i]] if i else 0
        s = c
        for _ in range(4):
            c = ((c << 1) | (c >> 7)) & 0xff
            s ^= c
        sbox[i] = s ^ 0x63
    inv = [0] * 256
    for i, s in enumerate(sbox):
        inv[s] = i
    enc = [(mul(s, 2) << 24) | (s << 16) | (s << 8) | mul(s, 3) for s in sbox]
    dec = [(mul(s, 14) << 24) | (mul(s, 9) << 16) | (mul(s, 13) << 8) | mul(s, 11) for s in inv]
    turn = lambda t, n: [((v >> n) | (v << (32 - n))) & _M32 for v in t]
    return (sbox, inv, [enc, turn(enc, 8), turn(enc, 16), turn(enc, 24)],
            [dec, turn(dec, 8), turn(dec, 16), turn(dec, 24)])


_SBOX, _INV, _TE, _TD = _aes_tables()


def _expand(key):
    w = list(struct.unpack(">4I", key))
    rcon = 1
    for i in range(4, 44):
        t = w[i - 1]
        if i % 4 == 0:
            t = ((t << 8) | (t >> 24)) & _M32
            t = ((_SBOX[t >> 24] << 24) | (_SBOX[(t >> 16) & 255] << 16)
                 | (_SBOX[(t >> 8) & 255] << 8) | _SBOX[t & 255]) ^ (rcon << 24)
            rcon = (rcon << 1) ^ (0x11b if rcon & 0x80 else 0)
        w.append(w[i - 4] ^ t)
    return w


def _aes_encrypt(buf, key, iv):
    """The game's AES-128-CBC: every block after the first is also XORed with key ^ iv."""
    w = _expand(key)
    t0, t1, t2, t3 = _TE
    s = _SBOX
    patch = [a ^ b for a, b in zip(struct.unpack(">4I", key), struct.unpack(">4I", iv))]
    prev = struct.unpack(">4I", iv)
    out = bytearray()
    for n, block in enumerate(struct.iter_unpack(">4I", buf)):
        a, b, c, d = (v ^ p ^ (q if n else 0) ^ k
                      for v, p, q, k in zip(block, prev, patch, w))
        for r in range(4, 40, 4):
            a, b, c, d = (
                t0[a >> 24] ^ t1[(b >> 16) & 255] ^ t2[(c >> 8) & 255] ^ t3[d & 255] ^ w[r],
                t0[b >> 24] ^ t1[(c >> 16) & 255] ^ t2[(d >> 8) & 255] ^ t3[a & 255] ^ w[r + 1],
                t0[c >> 24] ^ t1[(d >> 16) & 255] ^ t2[(a >> 8) & 255] ^ t3[b & 255] ^ w[r + 2],
                t0[d >> 24] ^ t1[(a >> 16) & 255] ^ t2[(b >> 8) & 255] ^ t3[c & 255] ^ w[r + 3])
        prev = (
            ((s[a >> 24] << 24) | (s[(b >> 16) & 255] << 16) | (s[(c >> 8) & 255] << 8) | s[d & 255]) ^ w[40],
            ((s[b >> 24] << 24) | (s[(c >> 16) & 255] << 16) | (s[(d >> 8) & 255] << 8) | s[a & 255]) ^ w[41],
            ((s[c >> 24] << 24) | (s[(d >> 16) & 255] << 16) | (s[(a >> 8) & 255] << 8) | s[b & 255]) ^ w[42],
            ((s[d >> 24] << 24) | (s[(a >> 16) & 255] << 16) | (s[(b >> 8) & 255] << 8) | s[c & 255]) ^ w[43])
        out += struct.pack(">4I", *prev)
    return bytes(out)


def _aes_decrypt(buf, key, iv):
    w = _expand(key)
    t0, t1, t2, t3 = _TD
    s, e = _INV, _SBOX
    k = list(w)
    for i in range(4, 40):
        v = w[i]
        k[i] = t0[e[v >> 24]] ^ t1[e[(v >> 16) & 255]] ^ t2[e[(v >> 8) & 255]] ^ t3[e[v & 255]]
    k0, k1, k2, k3 = w[40:44]
    rounds = [tuple(k[r:r + 4]) for r in range(36, 0, -4)]
    w0, w1, w2, w3 = w[:4]
    x0, x1, x2, x3 = (a ^ b for a, b in zip(struct.unpack(">4I", key), struct.unpack(">4I", iv)))
    p0, p1, p2, p3 = struct.unpack(">4I", iv)
    out = []
    for c0, c1, c2, c3 in struct.iter_unpack(">4I", buf):
        a, b, c, d = c0 ^ k0, c1 ^ k1, c2 ^ k2, c3 ^ k3
        for r0, r1, r2, r3 in rounds:
            a, b, c, d = (
                t0[a >> 24] ^ t1[(d >> 16) & 255] ^ t2[(c >> 8) & 255] ^ t3[b & 255] ^ r0,
                t0[b >> 24] ^ t1[(a >> 16) & 255] ^ t2[(d >> 8) & 255] ^ t3[c & 255] ^ r1,
                t0[c >> 24] ^ t1[(b >> 16) & 255] ^ t2[(a >> 8) & 255] ^ t3[d & 255] ^ r2,
                t0[d >> 24] ^ t1[(c >> 16) & 255] ^ t2[(b >> 8) & 255] ^ t3[a & 255] ^ r3)
        a, b, c, d = (
            ((s[a >> 24] << 24) | (s[(d >> 16) & 255] << 16) | (s[(c >> 8) & 255] << 8) | s[b & 255]) ^ w0 ^ p0,
            ((s[b >> 24] << 24) | (s[(a >> 16) & 255] << 16) | (s[(d >> 8) & 255] << 8) | s[c & 255]) ^ w1 ^ p1,
            ((s[c >> 24] << 24) | (s[(b >> 16) & 255] << 16) | (s[(a >> 8) & 255] << 8) | s[d & 255]) ^ w2 ^ p2,
            ((s[d >> 24] << 24) | (s[(c >> 16) & 255] << 16) | (s[(b >> 8) & 255] << 8) | s[a & 255]) ^ w3 ^ p3)
        if out:
            a, b, c, d = a ^ x0, b ^ x1, c ^ x2, d ^ x3
        out += (a, b, c, d)
        p0, p1, p2, p3 = c0, c1, c2, c3
    return struct.pack(">%dI" % len(out), *out)


def _add(p1, p2, a, p):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    if p1[0] == p2[0]:
        if (p1[1] + p2[1]) % p == 0:
            return None
        m = (3 * p1[0] * p1[0] + a) * pow(2 * p1[1], -1, p) % p
    else:
        m = (p2[1] - p1[1]) * pow(p2[0] - p1[0], -1, p) % p
    x = (m * m - p1[0] - p2[0]) % p
    return x, (m * (p1[0] - x) - p1[1]) % p


def _mul(k, pt, a, p):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt, a, p)
        pt = _add(pt, pt, a, p)
        k >>= 1
    return out


def _sqrt(n, p):
    n %= p
    if n == 0:
        return 0
    if pow(n, (p - 1) // 2, p) != 1:
        return None
    if p % 4 == 3:
        return pow(n, (p + 1) // 4, p)
    q, s = p - 1, 0
    while q % 2 == 0:
        q, s = q // 2, s + 1
    z = 2
    while pow(z, (p - 1) // 2, p) != p - 1:
        z += 1
    m, c, t, r = s, pow(z, q, p), pow(n, q, p), pow(n, (q + 1) // 2, p)
    while t != 1:
        i, u = 0, t
        while u != 1:
            u, i = u * u % p, i + 1
        b = pow(c, 1 << (m - i - 1), p)
        m, c = i, b * b % p
        t, r = t * c % p, r * b % p
    return r


def _murmur3(data):
    h = _M32
    n = len(data) & ~3
    for (k,) in struct.iter_unpack("<I", data[:n]):
        k = k * 0xcc9e2d51 & _M32
        k = ((k << 15) | (k >> 17)) & _M32
        h ^= k * 0x1b873593 & _M32
        h = ((h << 13) | (h >> 19)) & _M32
        h = (h * 5 + 0xe6546b64) & _M32
    if data[n:]:
        k = int.from_bytes(data[n:], "little") * 0xcc9e2d51 & _M32
        k = ((k << 15) | (k >> 17)) & _M32
        h ^= k * 0x1b873593 & _M32
    h ^= len(data)
    h = (h ^ (h >> 16)) * 0x85ebca6b & _M32
    h = (h ^ (h >> 13)) * 0xc2b2ae35 & _M32
    return h ^ (h >> 16)


def _account32(steam_id):
    return int(steam_id) & _M32


def _curve_index(steam_id):
    n = ((~_account32(steam_id) & _M32) * 5 & _M32) // 3
    return sum(n.to_bytes(4, "little")) & 0x7f


def _private(steam_id):
    return ~(_account32(steam_id) + STEAMID64_BASE) & _M64


def is_save(data):
    """A complete save with this lock and a good file hash."""
    body = len(data) - _HEADER - _TAIL - 12
    return (body > 0 and body % _BLOCK == 0 and data[:8] == b"DSSS\x02\0\0\0"
            and struct.unpack_from("<I", data, 8)[0] == _FLAG
            and 0 < struct.unpack_from("<Q", data, len(data) - 12)[0] <= body // _BLOCK * _DATA
            and struct.unpack_from("<I", data, len(data) - 4)[0] == _murmur3(data[:-4]))


def _blocks(data):
    return [data[i:i + _BLOCK] for i in range(_HEADER, len(data) - _TAIL - 12, _BLOCK)]


def _points(seg):
    v = [int.from_bytes(seg[i:i + 32], "little") for i in range(0, 128, 32)]
    return (v[0], v[1]), (v[2], v[3])


def _unlock(locked, steam_id):
    """The 32 bytes of AES key + iv inside a block's key section, or None when the
    block doesn't belong to this account."""
    p, a, b, _gx, _gy = _CURVES[_curve_index(steam_id)]
    out = b""
    for i in range(0, _KEYS, 128):
        c1, c2 = _points(locked[i:i + 128])
        for x, y in (c1, c2):
            if x >= p or (y * y - x * x * x - a * x - b) % p:
                return None
        s = _mul(_private(steam_id), c1, a, p)
        m = _add(c2, (s[0], -s[1] % p), a, p) if s else c2
        if m is None or m[0] // 100 > _M64:
            return None
        out += (m[0] // 100).to_bytes(8, "little")
    return out


def _lock(keys, steam_id):
    p, a, b, gx, gy = _CURVES[_curve_index(steam_id)]
    pub = _mul(_private(steam_id), (gx, gy), a, p)
    out = b""
    for i in range(0, 32, 8):
        base = int.from_bytes(keys[i:i + 8], "little") * 100
        for x in range(base, base + 100):
            y = _sqrt(x * x * x + a * x + b, p)
            if y is not None:
                break
        else:
            raise ValueError("no curve point for this key")
        k = int.from_bytes(os.urandom(8), "little") | 1
        for pt in (_mul(k, (gx, gy), a, p), _add((x, y), _mul(k, pub, a, p), a, p)):
            out += pt[0].to_bytes(32, "little") + pt[1].to_bytes(32, "little")
    return out


def belongs_to(data, steam_id):
    """Quick check, only looks at the first block's keys."""
    block = data[_HEADER:_HEADER + 0x20 + _KEYS]
    return _unlock(_aes_decrypt(block[0x20:], block[:16], block[16:32]), steam_id) is not None


def find_owner(data, candidates):
    for sid in candidates:
        if belongs_to(data, sid):
            return sid
    return None


def _open(data, steam_id):
    """[(block, locked keys, AES keys, hashed part of the plain data)], or None if the
    account is wrong or any block's checksum is off."""
    left = struct.unpack_from("<Q", data, len(data) - 12)[0]
    out = []
    for block in _blocks(data):
        locked = _aes_decrypt(block[0x20:0x20 + _KEYS], block[:16], block[16:32])
        keys = _unlock(locked, steam_id)
        if keys is None:
            return None
        size = min(_DATA, left)
        left -= size
        plain = _aes_decrypt(block[0x20 + _KEYS:-_HASH], keys[:16], keys[16:])
        plain = (plain[:size] + bytes(_DATA - size))[:_DATA - _HASH]
        if hashlib.sha3_256(block[:0x20] + locked + plain).digest() != block[-_HASH:]:
            return None
        out.append((block, locked, keys, plain))
    return out


def resign(data, old_id, new_id):
    """The same save, locked to new_id. Raises ValueError when old_id can't open it."""
    if not is_save(data):
        raise ValueError("not a save this can read")
    opened = _open(data, old_id)
    if opened is None:
        raise ValueError("the save doesn't open with the old account")
    out = data[:_HEADER]
    for block, _locked, keys, plain in opened:
        head, locked = block[:0x20], _lock(keys, new_id)
        out += (head + _aes_encrypt(locked, head[:16], head[16:]) + block[0x20 + _KEYS:-_HASH]
                + hashlib.sha3_256(head + locked + plain).digest())
    out += bytes(_TAIL) + data[-12:-4]
    out += struct.pack("<I", _murmur3(out))
    again = _open(out, new_id)
    if again is None or [b[3] for b in again] != [b[3] for b in opened]:
        raise ValueError("the converted save didn't pass its own check")
    return out
