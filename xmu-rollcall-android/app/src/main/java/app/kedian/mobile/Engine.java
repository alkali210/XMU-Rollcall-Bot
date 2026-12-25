package app.kedian.mobile;

import org.json.*;
import java.util.*;
import java.io.*;
import java.util.concurrent.*;

/** A single worker owns all transitions and PUTs. UI requests are consumed only
 * after fetching a fresh list for this same account. */
final class Engine {
    interface Events {
        long now();
        void event(String title,String message,int level);
        JSONObject locate() throws InterruptedException;
        boolean stopped();
    }
    static final class Row {
        final Rules.Item item;final String status;
        final boolean canSend,waiting;
        Row(Rules.Item i,String s,boolean send,boolean w){item=i;status=s;canSend=send;waiting=w;}
    }
    static final class Action {
        final String key,number;
        final JSONObject point;
        final int kind;
        final boolean skip;
        Action(Rules.Item it,boolean skip,String number,JSONObject point){
            this.key=it.key;this.kind=it.kind;this.skip=skip;this.number=number;this.point=point;
        }
    }
    private static class Track {
        boolean seen,attempted,accepted,verified,skip,blocked;
        long since;
        int position;
        String result="";
    }
    private final Map<String,Track> tracks=new LinkedHashMap<>();
    private final ConcurrentHashMap<String,Action> pending=new ConcurrentHashMap<>();
    private final Rules.CodeCache codes;
    private final String device,wait;
    private final Events events;
    private final Api api;
    private final int radar;
    private final boolean number;
    private final JSONArray places;
    volatile List<Row> rows=Collections.emptyList();
    boolean quick;
    Engine(Api api,Rules.CodeCache cache,Events events,String device,String wait,boolean number,int radar,JSONArray places){
        this.api=api;this.events=events;this.codes=cache;this.device=device;this.wait=wait;
        this.number=number;this.radar=radar;this.places=places;
    }
    boolean request(Action a){return pending.putIfAbsent(a.key,a)==null;}
    void tick()throws Exception{
        Set<String> requested=new HashSet<>(pending.keySet());
        List<Rules.Item> live=api.active();
        if(events.stopped())return;
        quick=false;
        List<Row> shown=new ArrayList<>();
        for(Rules.Item it:live){
            if(events.stopped())return;
            Action action=requested.remove(it.key)?pending.remove(it.key):null;
            Track t=tracks.get(it.key);
            if(t==null){t=new Track();tracks.put(it.key,t);}
            Row row=check(it,t,action);
            if(row!=null)shown.add(row);
        }
        for(String key:requested)if(pending.remove(key)!=null)events.event("任务已结束","列表中已无这项签到，已取消提交",0);
        while(tracks.size()>200)tracks.remove(tracks.keySet().iterator().next());
        rows=Collections.unmodifiableList(shown);
    }
    private Row locked(Rules.Item it,String what){return new Row(it,what,false,false);}
    private Row manual(Rules.Item it,String what){return new Row(it,what,it.kind!=Rules.QR,false);}
    private Row check(Rules.Item it,Track t,Action action)throws Exception {
        if(it.signed){
            if(t.seen&&!t.verified)events.event(it.title,"平台已确认签到",1);
            t.verified=true;codes.close(it.key,events.now());return it.expired?null:locked(it,"已签到");
        }
        if(!it.pending||t.verified||codes.stopped(it.key,events.now())){
            if(it.expired || !it.pending)codes.close(it.key,events.now());
            return it.expired?null:locked(it,"当前无需提交");
        }
        if(!t.seen){
            t.seen=true;
            events.event(it.title,it.type()+(it.kind==Rules.QR?" · 请用校方应用扫码":" · 已发现"),2);
        }
        if(it.kind==Rules.QR)return locked(it,"请打开校方应用扫码");
        if(t.accepted)return locked(it,"已提交，请在平台核对");
        if(action!=null && it.kind!=action.kind)return manual(it,"签到方式已变，请重新确认");
        if(action!=null && action.skip)t.skip=true;
        boolean direct=action!=null && !action.skip;
        if(t.attempted&&!direct)return manual(it,t.result);
        String code=null; JSONObject place=null;
        if(direct){
            code=action.number;place=action.point;
            if(it.kind==Rules.NUMBER?!Rules.code(code):place==null||!Rules.point(place.optDouble("lat"),place.optDouble("lon")))
                return manual(it,"内容有误，请重新填写");
        }else {
            if(it.kind==Rules.NUMBER){
                if(!number)return manual(it,"等你输入课堂数字码");
                if(codes.read(it.key,events.now())==null)return manual(it,"等待推送，也可手动输入");
            }else {
                if(radar==0)return manual(it,"等你选择签到位置");
                if(radar==2 && places.length()==0)return manual(it,"请手动选择位置");
            }
            if(!t.skip&&!wait.equals("0")){
                if(t.since==0)t.since=events.now();
                if(events.now()-t.since>=300000){
                    t.since=0;
                    return manual(it,"等待超时，下一轮重新检查");
                }
                int[] count=null;
                if(!t.blocked){
                    try{count=api.counts(it.rid);}
                    catch(Api.Problem e){
                        if(e.status==403||e.status==404)t.blocked=true;
                        else throw e;
                    }catch(JSONException ignored){}
                }
                if(count==null||count[0]<Rules.threshold(wait,count[1])){
                    quick|=!t.blocked;
                    String status=count==null?"暂无人数，可跳过等待":"已签 "+count[0]+" 人 · 等到 "+Rules.threshold(wait,count[1])+" 人";
                    return new Row(it,status,true,true);
                }
            }
            if(it.kind==Rules.NUMBER){
                code=codes.read(it.key,events.now());
                if(code==null)return manual(it,"数字码已失效，请手动输入");
            }else if(radar==1){
                place=events.locate();
                if(place==null){
                    t.attempted=true;t.result="未获取到定位，请手动签到";
                    events.event(it.title,t.result,3);return manual(it,t.result);
                }
            }else place=places.optJSONObject(t.position);
        }
        // Recheck the authoritative list after a potentially slow wait or GPS fix.
        if(!direct && ((!t.skip && !wait.equals("0")) || it.kind==Rules.RADAR)){
            boolean allowed=false;
            for(Rules.Item next:api.active())if(next.key.equals(it.key)&&it.kind==next.kind&&next.pending)allowed=true;
            if(!allowed)return locked(it,"状态已变化，已取消提交");
        }
        if(events.stopped()||codes.stopped(it.key,events.now()))return locked(it,"已停止");
        if(!direct&&it.kind==Rules.NUMBER){
            code=codes.read(it.key,events.now());
            if(code==null)return manual(it,"推送已失效，请手动输入");
        }
        t.attempted=true;t.result="结果未知，请核对后再操作";
        try{
            api.answer(it,code,place,device);
            t.accepted=true;quick=true;
            events.event(it.title,it.type()+"已提交，待平台确认",0);
            return locked(it,"已提交，等待确认");
        }catch(Api.Problem e){
            if(e.auth||e.retry){events.event(it.title,t.result,3);throw e;}
            if(!direct && it.kind==Rules.RADAR && radar==2 && (e.status==400 || e.status==422) && t.position+1<places.length()){
                t.position++;t.attempted=false;quick=true;return manual(it,"该位置未通过，将检查下一处");
            }
            t.result="提交未通过（"+e.status+"），请手动核对";
        }catch(IOException e){
            events.event(it.title,t.result,3);throw e;
        }
        events.event(it.title,t.result,3);return manual(it,t.result);
    }
}
